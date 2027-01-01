# Cockpit für Android

Die App zeigt die Oberfläche unter `/app` des eigenen Servers und ergänzt, was ein Browser nicht kann: Push ohne Chrome,
Kamera, Downloads und die Zurück-Taste. Neue Funktionen der Oberfläche kommen mit dem Server-Update, eine neue APK
braucht es nur bei Änderungen in diesem Ordner.

- Android 8 oder neuer, Handy und Tablet, jede Ausrichtung
- Beim ersten Start die Serveradresse eingeben. Außerhalb des eigenen Netzes nur `https`.
- Push läuft über die Google Play-Dienste im Web-Push-Format. Der Server braucht dafür nur Zugriff auf `fcm.googleapis.com`,
  ein Firebase-Projekt ist nicht nötig. Ohne Play-Dienste geht ein UnifiedPush-Verteiler wie ntfy.

## Bauen

JDK 17 oder neuer und das Android-SDK (`ANDROID_HOME`) werden gebraucht.

```
./gradlew testDebugUnitTest lintDebug
./gradlew assembleRelease      # app/build/outputs/apk/release/app-release.apk
```

Für die Signatur `keystore.properties` hier ablegen (nie committen):

```
storeFile=/pfad/cockpit-signatur.jks
storePassword=…
keyAlias=cockpit
keyPassword=…
```

Updates installieren sich nur über eine vorhandene App, wenn sie mit demselben Schlüssel signiert sind. Vor jeder neuen APK
`versionCode` und `versionName` in `app/build.gradle.kts` erhöhen.
