package de.ithilfehansen.cockpit

import java.net.URI

/** Serveradresse und Links bewerten. Ohne Android-Klassen, damit es sich direkt testen lässt. */
object Address {
    private val LOCAL_SUFFIX = listOf(".local", ".lan", ".internal", ".intern", ".home.arpa", ".fritz.box")

    /** Adressen im eigenen Netz. Nur dort ist http ohne Verschlüsselung erlaubt. */
    fun isPrivate(host: String): Boolean {
        val h = host.lowercase().removeSurrounding("[", "]")
        if (h.contains(':')) return h == "::1" || h.startsWith("fc") || h.startsWith("fd") || h.startsWith("fe80:")
        val p = h.split('.').map { it.toIntOrNull() ?: -1 }
        if (p.size == 4 && p.all { it in 0..255 }) {
            return p[0] == 10 || p[0] == 127 || (p[0] == 192 && p[1] == 168) || (p[0] == 172 && p[1] in 16..31) ||
                (p[0] == 169 && p[1] == 254) || (p[0] == 100 && p[1] in 64..127)
        }
        return !h.contains('.') || LOCAL_SUFFIX.any { h.endsWith(it) }
    }

    /** Schema, Host und Port einer Adresse, kleingeschrieben und ohne Standardport. null = keine brauchbare Adresse. */
    fun origin(url: String): String? {
        val u = runCatching { URI(url.trim()) }.getOrNull() ?: return null
        val scheme = u.scheme?.lowercase() ?: return null
        val host = u.host?.lowercase() ?: return null
        if (scheme != "https" && scheme != "http") return null
        val port = if (u.port == -1 || u.port == (if (scheme == "https") 443 else 80)) "" else ":${u.port}"
        return "$scheme://$host$port"
    }

    fun allowed(origin: String) = origin.startsWith("https://") || isPrivate(URI(origin).host)

    /** Mögliche Server zu einer Eingabe: ohne Schema zuerst https, im eigenen Netz danach http. */
    fun candidates(input: String): List<String> {
        val text = input.trim()
        if (text.isEmpty()) return emptyList()
        val all = if (text.contains("://")) listOf(text) else listOf("https://$text", "http://$text")
        return all.mapNotNull(::origin).filter(::allowed)
    }

    /** Ziel einer Push-Meldung in der App, wie in frontend/public/sw.js. */
    fun appPath(url: String): String {
        val path = url.substringBefore('?').substringBefore('#')
        return when {
            path == "/rss" -> "/app/feeds"
            path == "/tickets" || Regex("/(hosts|network)/\\d+").matches(path) -> "/app$path"
            else -> "/app"
        }
    }

    fun isAppPath(path: String?) = path == "/app" || path?.startsWith("/app/") == true
}
