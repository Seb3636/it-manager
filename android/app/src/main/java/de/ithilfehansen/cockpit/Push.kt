package de.ithilfehansen.cockpit

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import org.json.JSONObject
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.UnifiedPush
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage

/**
 * Web-Push ohne Browser: Die App holt sich bei den Play-Diensten ein normales Web-Push-Abo (Adresse und Schlüssel),
 * das der Server wie das eines Browsers behandelt. Meldungen sind bis aufs Gerät verschlüsselt, ein Firebase-Projekt ist nicht nötig.
 */
object Push {
    private val main = Handler(Looper.getMainLooper())
    private var waiting: ((String?, String?) -> Unit)? = null
    private val timeout = Runnable { answer(null, "Die Push-Anmeldung hat nicht geantwortet. Bitte später noch einmal versuchen.") }

    /** done(abo, fehler) kommt immer im Hauptthread und genau einmal. */
    fun enable(context: Context, vapid: String, done: (String?, String?) -> Unit) {
        answer(null, "Abgebrochen")
        val available = UnifiedPush.getDistributors(context)
        val distributor = available.find { it == context.packageName } ?: available.firstOrNull()
            ?: return done(null, "Auf diesem Gerät fehlen die Google Play-Dienste.")
        waiting = done
        main.postDelayed(timeout, 30_000)
        try {
            UnifiedPush.saveDistributor(context, distributor)
            UnifiedPush.register(context, vapid = vapid)
        } catch (e: Exception) {
            answer(null, "Der Push-Schlüssel des Servers ist ungültig.")
        }
    }

    fun disable(context: Context) {
        Prefs(context).push = null
        UnifiedPush.unregister(context)
    }

    /** Aufruf aus dem PushService, der auch in anderen Threads laufen kann */
    internal fun finish(subscription: String?, error: String?) { main.post { answer(subscription, error) } }

    private fun answer(subscription: String?, error: String?) {
        main.removeCallbacks(timeout)
        val w = waiting
        waiting = null
        w?.invoke(subscription, error)
    }

    fun show(context: Context, d: JSONObject) {
        if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        val severity = d.optString("severity")
        val channel = when (severity) { "critical" -> "critical"; "resolved" -> "resolved"; else -> "default" }
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannels(listOf(
            NotificationChannel("critical", "Störungen", NotificationManager.IMPORTANCE_HIGH),
            NotificationChannel("default", "Warnungen und Hinweise", NotificationManager.IMPORTANCE_DEFAULT),
            NotificationChannel("resolved", "Entwarnungen", NotificationManager.IMPORTANCE_LOW),
        ))
        // gleiches Kennzeichen = gleiche Störung: Die Entwarnung ersetzt die Störungsmeldung
        val tag = d.optString("tag").takeIf { it.isNotEmpty() && it != "null" } ?: "m${System.nanoTime()}"
        val open = Intent(context, MainActivity::class.java)
            .putExtra(MainActivity.PATH, Address.appPath(d.optString("url", "/")))
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        val body = d.optString("body")
        NotificationManagerCompat.from(context).notify(tag, 1, NotificationCompat.Builder(context, channel)
            .setSmallIcon(R.drawable.ic_notify)
            .setColor(context.getColor(if (severity == "critical") R.color.crit else R.color.accent))
            .setContentTitle(d.optString("title").ifEmpty { context.getString(R.string.app_name) })
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(context, tag.hashCode(), open, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            .build())
    }
}

class PushReceiver : PushService() {
    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        val keys = endpoint.pubKeySet ?: return Push.finish(null, "Der Push-Dienst liefert keine Schlüssel.")
        val sub = JSONObject().put("endpoint", endpoint.url)
            .put("keys", JSONObject().put("p256dh", keys.pubKey).put("auth", keys.auth)).toString()
        Prefs(this).push = sub      // hat sich die Adresse geändert, meldet die Seite sie beim nächsten Öffnen dem Server
        Push.finish(sub, null)
    }

    override fun onMessage(message: PushMessage, instance: String) {
        if (!message.decrypted) return
        val d = runCatching { JSONObject(String(message.content)) }.getOrNull() ?: return
        Push.show(this, d)
    }

    override fun onRegistrationFailed(reason: FailedReason, instance: String) = Push.finish(null, when (reason) {
        FailedReason.NETWORK -> "Keine Internetverbindung zum Push-Dienst."
        FailedReason.ACTION_REQUIRED -> "Die Google Play-Dienste sind auf diesem Gerät nicht bereit."
        else -> "Der Push-Dienst hat die Anmeldung abgelehnt."
    })

    override fun onUnregistered(instance: String) { Prefs(this).push = null }
}
