package de.ithilfehansen.cockpit

import android.content.Context
import androidx.core.content.edit

class Prefs(context: Context) {
    private val p = context.applicationContext.getSharedPreferences("cockpit", Context.MODE_PRIVATE)

    var server: String?
        get() = p.getString("server", null)
        set(v) = p.edit { putString("server", v) }

    /** Farben der Systemleisten vom letzten Start, damit beim Öffnen nichts umspringt. */
    var bars: String?
        get() = p.getString("bars", null)
        set(v) = p.edit { putString("bars", v) }

    /** Push-Abo im Format von PushSubscription.toJSON() */
    var push: String?
        get() = p.getString("push", null)
        set(v) = p.edit { putString("push", v) }
}
