package de.ithilfehansen.cockpit

import android.net.Uri
import android.os.Bundle
import android.view.View

/** Volle Oberfläche, Bilder und Dokumente des Servers über der App, mit derselben Anmeldung. */
class FullActivity : WebActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (isFinishing) return
        findViewById<View>(R.id.toolbar).visibility = View.VISIBLE
        findViewById<View>(R.id.close).setOnClickListener { finish() }
        findViewById<View>(R.id.server).visibility = View.GONE
        val url = intent.data
        if (url == null || !sameOrigin(url)) finish() else web.loadUrl(url.toString())
    }

    override fun route(url: Uri): Boolean {
        if (sameOrigin(url)) return false
        external(url)
        return true
    }
}
