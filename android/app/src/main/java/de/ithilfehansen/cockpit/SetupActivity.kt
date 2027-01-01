package de.ithilfehansen.cockpit

import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.util.AttributeSet
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.UnknownHostException
import javax.net.ssl.SSLException
import kotlin.concurrent.thread

/** Serveradresse eingeben und prüfen, beim ersten Start und unter „Server wechseln“. */
class SetupActivity : ComponentActivity() {
    private lateinit var address: EditText
    private lateinit var connect: Button
    private lateinit var message: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(SystemBarStyle.dark(Color.TRANSPARENT), SystemBarStyle.dark(Color.TRANSPARENT))
        super.onCreate(savedInstanceState)
        setContentView(R.layout.setup)
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.root)) { v, insets ->
            val i = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            v.setPadding(i.left, i.top, i.right, i.bottom)
            WindowInsetsCompat.CONSUMED
        }
        address = findViewById(R.id.address)
        connect = findViewById(R.id.connect)
        message = findViewById(R.id.message)
        if (savedInstanceState == null) address.setText(Prefs(this).server.orEmpty())
        connect.setOnClickListener { check() }
        address.setOnEditorActionListener { _, action, _ -> (action == EditorInfo.IME_ACTION_GO).also { if (it) check() } }
    }

    private fun check() {
        if (!connect.isEnabled) return
        val list = Address.candidates(address.text.toString())
        if (list.isEmpty()) return fail(if (address.text.startsWith("http://")) "Außerhalb des eigenen Netzes geht nur https." else "Bitte eine gültige Adresse eingeben.")
        connect.isEnabled = false
        message.visibility = View.GONE
        thread {
            var error = ""
            val found = list.firstNotNullOfOrNull { c ->
                // aussagekräftig ist der Fehler der ersten Adresse, http ist nur der zweite Versuch
                runCatching { probe(c) }.onFailure { if (error.isEmpty()) error = explain(it) }.getOrNull()
            }
            runOnUiThread { if (!isDestroyed) { connect.isEnabled = true; if (found != null) save(found) else fail(error) } }
        }
    }

    /** Liefert den tatsächlichen Server (nach Weiterleitungen), wenn dort ein Cockpit mit App-Oberfläche läuft. */
    private fun probe(server: String): String {
        var url = URL("$server/app.webmanifest")
        repeat(5) {
            val c = url.openConnection() as HttpURLConnection
            c.connectTimeout = 6000
            c.readTimeout = 8000
            c.instanceFollowRedirects = false
            try {
                if (c.responseCode in 300..399) {
                    url = URL(url, c.getHeaderField("Location") ?: throw NotCockpit())
                    if (Address.origin(url.toString())?.let(Address::allowed) != true) throw NotCockpit()
                    return@repeat
                }
                if (c.responseCode in 500..599) throw Unavailable()
                val id = if (c.responseCode == 200) runCatching { JSONObject(c.inputStream.bufferedReader().readText()).optString("id") }.getOrNull() else null
                if (id != "/app") throw NotCockpit()
                return Address.origin(url.toString())!!
            } finally { c.disconnect() }
        }
        throw NotCockpit()
    }

    private fun explain(e: Throwable) = when (e) {
        is NotCockpit -> "Unter dieser Adresse läuft kein Cockpit oder es ist älter als die App-Oberfläche."
        is Unavailable -> "Der Server antwortet gerade nicht, vielleicht startet er neu."
        is SSLException -> "Keine sichere Verbindung: Das Zertifikat passt nicht oder ist abgelaufen."
        is UnknownHostException -> "Diese Adresse wurde nicht gefunden. Tippfehler oder kein Internet?"
        else -> "Der Server ist nicht erreichbar. Eventuell ist ein VPN nötig."
    }

    private fun save(server: String) {
        val prefs = Prefs(this)
        if (prefs.server != null && prefs.server != server) Push.disable(this)      // das alte Cockpit soll hier nichts mehr melden
        prefs.server = server
        startActivity(Intent(this, MainActivity::class.java))
        finish()
    }

    private fun fail(text: String) {
        message.text = text
        message.visibility = View.VISIBLE
    }

    private class NotCockpit : Exception()
    private class Unavailable : Exception()
}

/** Spalte, die auf Tablets nicht über die ganze Breite läuft */
class NarrowColumn(context: Context, attrs: AttributeSet) : LinearLayout(context, attrs) {
    override fun onMeasure(w: Int, h: Int) {
        val max = (440 * resources.displayMetrics.density).toInt()
        super.onMeasure(MeasureSpec.makeMeasureSpec(minOf(MeasureSpec.getSize(w), max), MeasureSpec.EXACTLY), h)
    }
}
