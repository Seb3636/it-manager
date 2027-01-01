package de.ithilfehansen.cockpit

import android.annotation.SuppressLint
import android.app.DownloadManager
import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.net.Uri
import android.net.http.SslError
import android.os.Bundle
import android.os.Environment
import android.os.SystemClock
import android.provider.MediaStore
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.TextView
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.addCallback
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.FileProvider
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import java.io.File

/** Gemeinsamer Rahmen: WebView, Ränder der Systemleisten, Fotoauswahl, Downloads und Fehlerseite. */
abstract class WebActivity : ComponentActivity() {
    protected lateinit var web: WebView
    protected lateinit var server: String
    private var failed = false
    protected var broken = false
    private var files: ValueCallback<Array<Uri>>? = null
    private var photo: Uri? = null

    private val picker = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
        val clip = r.data?.clipData
        val picked = when {
            r.resultCode != RESULT_OK -> null
            clip != null -> Array(clip.itemCount) { clip.getItemAt(it).uri }
            r.data?.data != null -> arrayOf(r.data!!.data!!)
            else -> photo?.let { arrayOf(it) }      // Kamera: Bild liegt in der vorbereiteten Datei
        }
        files?.onReceiveValue(picked)
        files = null
    }

    private val page get() = findViewById<ViewGroup>(R.id.page)

    /** true = Link wurde behandelt, false = im WebView laden */
    abstract fun route(url: Uri): Boolean
    open fun pageStarted(url: String) {}
    open fun pageFinished() {}
    open fun back() { if (!broken && web.canGoBack()) web.goBack() else finish() }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(SystemBarStyle.dark(Color.TRANSPARENT), SystemBarStyle.dark(Color.TRANSPARENT))
        super.onCreate(savedInstanceState)
        server = Prefs(this).server ?: run {
            startActivity(Intent(this, SetupActivity::class.java))
            finish()
            return
        }
        setContentView(R.layout.web)
        val bottom = findViewById<View>(R.id.bottom)
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.root)) { v, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime())
            v.setPadding(bars.left, bars.top, bars.right, 0)
            bottom.layoutParams = bottom.layoutParams.apply { height = maxOf(bars.bottom, ime.bottom) }
            WindowInsetsCompat.CONSUMED
        }
        web = WebView(this)
        web.setBackgroundColor(getColor(R.color.bg))
        page.addView(web, ViewGroup.LayoutParams(-1, -1))
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            javaScriptCanOpenWindowsAutomatically = true
            builtInZoomControls = true
            displayZoomControls = false
            useWideViewPort = true
            loadWithOverviewMode = true
            allowFileAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            userAgentString = "$userAgentString CockpitApp/${BuildConfig.VERSION_NAME}"
        }
        web.webViewClient = Client()
        web.webChromeClient = Chrome()
        web.setDownloadListener { url, _, disposition, mime, _ -> download(url, disposition, mime) }
        findViewById<Button>(R.id.retry).setOnClickListener { retry() }
        findViewById<Button>(R.id.server).setOnClickListener { changeServer() }
        onBackPressedDispatcher.addCallback(this) { back() }
    }

    fun sameOrigin(url: Uri) = Address.origin(url.toString()) == server

    fun external(url: Uri) {
        if (url.scheme !in listOf("http", "https", "tel", "mailto", "sms", "geo")) return
        try { startActivity(Intent(Intent.ACTION_VIEW, url)) } catch (_: ActivityNotFoundException) { toast("Dafür ist keine passende App installiert.") }
    }

    fun changeServer() = startActivity(Intent(this, SetupActivity::class.java))
    fun toast(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()

    private fun retry() {
        if (broken) return recreate()
        failed = false
        web.reload()
    }

    private fun showError(text: String) {
        failed = true
        findViewById<TextView>(R.id.error_text).text = text
        findViewById<View>(R.id.error).visibility = View.VISIBLE
    }

    private fun download(url: String, disposition: String?, mime: String?) {
        val uri = Uri.parse(url)
        if (uri.scheme != "https" && uri.scheme != "http") return toast("Diese Datei lässt sich nur im Browser speichern.")
        val name = URLUtil.guessFileName(url, disposition, mime)
        val request = DownloadManager.Request(uri).setMimeType(mime).setTitle(name)
            .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
        // ab Android 10 braucht der Ordner „Downloads“ keine Berechtigung, davor bleibt die Datei im App-Ordner
        if (android.os.Build.VERSION.SDK_INT >= 29) request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name)
        else request.setDestinationInExternalFilesDir(this, Environment.DIRECTORY_DOWNLOADS, name)
        if (sameOrigin(uri)) CookieManager.getInstance().getCookie(url)?.let { request.addRequestHeader("Cookie", it) }
        getSystemService(DownloadManager::class.java).enqueue(request)
        toast("Download gestartet")
    }

    override fun onResume() {
        super.onResume()
        if (::web.isInitialized) { if (!broken) web.onResume(); if (failed && !broken) retry() }
    }

    override fun onPause() {
        super.onPause()
        CookieManager.getInstance().flush()
    }

    override fun onDestroy() {
        super.onDestroy()
        if (::web.isInitialized && !broken) { (web.parent as? ViewGroup)?.removeView(web); web.destroy() }
    }

    private inner class Client : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) =
            request.isForMainFrame && route(request.url)

        override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) { failed = false; pageStarted(url) }

        override fun onPageFinished(view: WebView, url: String) {
            if (!failed) findViewById<View>(R.id.error).visibility = View.GONE
            pageFinished()
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) showError("Das Cockpit ist gerade nicht erreichbar. Prüfe die Internetverbindung oder das VPN.")
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            if (request.isForMainFrame && response.statusCode >= 500) showError("Das Cockpit antwortet gerade nicht, vielleicht startet es neu (Fehler ${response.statusCode}).")
        }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            handler.cancel()
            if (Uri.parse(error.url).let { sameOrigin(it) }) showError("Das Zertifikat des Servers ist ungültig oder abgelaufen. Die Verbindung wurde zum Schutz deiner Zugangsdaten beendet.")
        }

        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            // einmal neu aufbauen; stürzt die Anzeige sofort wieder ab, nicht endlos wiederholen
            val now = SystemClock.elapsedRealtime()
            val again = lastCrash != 0L && now - lastCrash < 60_000
            lastCrash = now
            if (!again) { recreate(); return true }
            page.removeView(web)
            web.destroy()
            broken = true
            showError("Die Anzeige ist wiederholt abgestürzt. Aktualisiere „Android System WebView“ und Chrome im Play Store.")
            return true
        }
    }

    private inner class Chrome : WebChromeClient() {
        override fun onReceivedTitle(view: WebView, title: String?) { findViewById<TextView>(R.id.title).text = title }

        override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
            files?.onReceiveValue(null)
            files = callback
            val pick = params.createIntent().apply {
                if (params.mode == FileChooserParams.MODE_OPEN_MULTIPLE) putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
            }
            val chooser = Intent.createChooser(pick, null)
            photo = null
            if (params.acceptTypes.any { it.startsWith("image/") }) camera()?.let { chooser.putExtra(Intent.EXTRA_INITIAL_INTENTS, arrayOf(it)) }
            return try { picker.launch(chooser); true } catch (_: ActivityNotFoundException) { files = null; false }
        }
    }

    private fun camera(): Intent? {
        val intent = Intent(MediaStore.ACTION_IMAGE_CAPTURE)
        if (intent.resolveActivity(packageManager) == null) return null
        val dir = File(cacheDir, "photos").apply { mkdirs() }
        dir.listFiles()?.filter { it.lastModified() < System.currentTimeMillis() - 86_400_000 }?.forEach { it.delete() }
        photo = FileProvider.getUriForFile(this, "$packageName.files", File(dir, "foto-${System.currentTimeMillis()}.jpg"))
        return intent.putExtra(MediaStore.EXTRA_OUTPUT, photo)
            .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }

    private companion object { var lastCrash = 0L }
}
