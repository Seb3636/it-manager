package de.ithilfehansen.cockpit

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.View
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.view.WindowCompat
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONObject

/** Die App-Oberfläche (/app des Servers). Seiten der vollen Oberfläche öffnen in FullActivity, fremde Links im Browser. */
class MainActivity : WebActivity() {
    private var signingIn = false                                   // SSO läuft: Seiten des Anmeldedienstes im Fenster lassen
    private var afterPermission: ((Boolean) -> Unit)? = null
    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> afterPermission?.invoke(ok); afterPermission = null }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (isFinishing) return
        Prefs(this).bars?.let { runCatching { paint(JSONObject(it)) } }
        // Die Brücke gibt es nur auf Seiten des eigenen Servers, nicht beim SSO-Dienst
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            WebViewCompat.addWebMessageListener(web, "CockpitNative", setOf(server)) { _, message, _, mainFrame, reply ->
                if (mainFrame) message.data?.let { handle(JSONObject(it), reply) }
            }
        }
        open(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (Prefs(this).server != server) { setIntent(intent); recreate(); return }
        if (intent.hasExtra(PATH)) { if (broken) { setIntent(intent); recreate() } else open(intent) }
    }

    private fun open(intent: Intent) {
        val path = intent.getStringExtra(PATH)?.takeIf { Address.isAppPath(it) } ?: "/app"
        intent.removeExtra(PATH)
        web.loadUrl(server + path)
    }

    override fun route(url: Uri): Boolean {
        if (sameOrigin(url)) {
            val path = url.path.orEmpty()
            if (path == "/api/auth/oidc/login") signingIn = true
            if (Address.isAppPath(path) || path.startsWith("/api/auth/oidc/")) return false
            startActivity(Intent(this, FullActivity::class.java).setData(url))
            return true
        }
        if (signingIn && Address.origin(url.toString())?.let(Address::allowed) == true) return false
        external(url)
        return true
    }

    override fun pageFinished() {
        // nach der SSO-Anmeldung führt „Zurück“ nicht mehr zum Anmeldedienst
        if (signingIn && Address.isAppPath(Uri.parse(web.url ?: return).path) && sameOrigin(Uri.parse(web.url))) { signingIn = false; web.clearHistory() }
    }

    override fun back() {
        if (broken) return finish()
        web.evaluateJavascript("!!(window.cockpitBack && window.cockpitBack())") { handled ->
            if (handled != "true") { if (web.canGoBack()) web.goBack() else moveTaskToBack(true) }
        }
    }

    // ---------------------------------------------------------------- Nachrichten der Seite (frontend/app/native.js)
    private fun handle(m: JSONObject, reply: JavaScriptReplyProxy) {
        fun answer(data: Any?, error: String? = null) =
            reply.postMessage(JSONObject().put("id", m.optInt("id")).put("data", data ?: JSONObject.NULL).put("error", error).toString())
        when (m.optString("type")) {
            "info" -> answer(JSONObject().put("version", BuildConfig.VERSION_NAME).put("server", server))
            "bars" -> { if (runCatching { paint(m) }.isSuccess) Prefs(this).bars = m.toString(); answer(true) }
            "server" -> { answer(true); changeServer() }
            "push.get" -> answer(Prefs(this).push?.let(::JSONObject))
            "push.on" -> askPermission { ok ->
                if (!ok) answer(null, "Benachrichtigungen sind für Cockpit blockiert. Bitte in den Android-Einstellungen erlauben.")
                else Push.enable(this, m.optString("key")) { sub, error -> answer(sub?.let(::JSONObject), error) }
            }
            "push.off" -> { Push.disable(this); answer(true) }
            else -> answer(null, "Diese Funktion braucht eine neuere Version der App.")
        }
    }

    private fun askPermission(then: (Boolean) -> Unit) {
        if (Build.VERSION.SDK_INT < 33 || checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) return then(true)
        afterPermission = then
        permission.launch(Manifest.permission.POST_NOTIFICATIONS)
    }

    private fun paint(m: JSONObject) {
        val top = color(m.getString("top"))
        val light = m.optBoolean("light")
        findViewById<View>(R.id.root).setBackgroundColor(top)
        findViewById<View>(R.id.bottom).setBackgroundColor(color(m.getString("bottom")))
        web.setBackgroundColor(top)
        WindowCompat.getInsetsController(window, window.decorView).apply { isAppearanceLightStatusBars = light; isAppearanceLightNavigationBars = light }
    }

    /** CSS-Farbe, auch in der Kurzform #fff */
    private fun color(css: String) = Color.parseColor(if (css.length == 4) "#" + css.drop(1).map { "$it$it" }.joinToString("") else css)

    companion object { const val PATH = "path" }
}
