# IT-Manager

Selbst gehostetes Management-Tool für Linux-Server, Docker und Zertifikate – ein Container, SQLite, Web-UI.

## Start

```bash
cp .env.example .env        # optional: ITM_ADMIN_PASSWORD setzen
docker compose up -d --build
docker compose logs | grep "Initialer Admin"   # falls kein Passwort gesetzt
```

UI: `http://<host>:8095` – danach unter **Profil** Passwort ändern und 2FA aktivieren.

Für den Betrieb hinter einem Reverse Proxy mit HTTPS: `ITM_COOKIE_SECURE=true` und unter **Einstellungen** die öffentliche URL eintragen.

## Funktionen

| Bereich | Inhalt |
|---|---|
| **Monitoring** | Agentless per SSH (alle 30 s) oder eigener Agent (alle 10 s, per Klick via SSH installiert, Python-stdlib). CPU, RAM, Disks, Netz, Load, Temperatur, Docker-Container, fehlgeschlagene systemd-Units, ausstehende Updates, Reboot-Bedarf. Verlauf 14 Tage. Live-Updates per WebSocket. |
| **Handy-App** | Installierbare Web-App unter `/app` (Android und iOS): Lage aller Geräte auf einen Blick, Alarme bestätigen, Hosts mit Verlauf, Container, Updates und Neustart, Tickets mit Foto anlegen und erledigen, RSS-Meldungen mit Treffern zu den Schlüsselbegriffen lesen, Push. Gleicher Login wie die Weboberfläche; Installation und Push brauchen HTTPS. |
| **Android-App** | Dieselbe Oberfläche als APK für Handy und Tablet (`android/`, Bau siehe dort): eigene Push-Kanäle für Störungen, Warnungen und Entwarnungen, Fotos direkt aus der Kamera, Downloads. Auf Tablets stehen Liste und Detail nebeneinander. |
| **Management** | Web-Terminal (xterm.js), Befehle/Skripte auf mehreren Hosts parallel, Docker-Container (Start/Stop/Restart/Logs), Compose-Projekte (Update = pull + up -d), systemd-Dienste, Journal, apt/dnf-Updates, Neustart. |
| **Automatisierung** | Skript-Bibliothek (bash/sh/python3/perl, optional sudo) mit Vorlagen, Cron-Zeitpläne pro Host oder Tag, Ausführungsverlauf mit Ausgabe pro Host. |
| **Zertifikate** | ACME DNS-01 via [lego](https://go-acme.github.io/lego/) (Cloudflare, Hetzner, INWX, IONOS, Netcup, Technitium, … >180 Provider), Let's Encrypt/ZeroSSL/Google, Wildcards, automatische Erneuerung (03:17 und 15:17). |
| **Verteilung** | Linux via SFTP (Pfade, Rechte, Besitzer, Kombi-PEM, Reload-Befehl), Sophos Firewall (XML-API, optional Upload der Aussteller-CA), Proxmox VE (API), Webhook. Automatisch nach Erneuerung, Download als ZIP/PEM/PFX. |
| **Netzwerkgeräte** | Eigene Gerätekategorie neben Hosts. **SNMP** (v2c/v3, wiederverwendbare SNMP-Zugänge) für Switches/Router/Firewalls: Port-Panel (auch Stacks), Link-Status, Speed/Duplex, PVID, Untagged/Tagged-VLANs, Traffic, Fehler, PoE, LLDP, MAC-Tabelle, VLAN-Matrix, MAC-Suche, Überwachung einzelner Ports, Traffic-Verlauf. **Ping** (ICMP ohne root) für Drucker, Kameras, APs, USV, IoT: Erreichbarkeit, Antwortzeit, Paketverlust mit Verlauf. |
| **Sophos Firewall** | Integration für SFOS/XGS: XML-API (Interfaces/VLANs mit Link-Status, Dienste, IPsec, Gateways, SD-WAN, DHCP, ATP, Regel-/Objektzähler) plus SFOS-MIB per SNMP (Firmware, CPU/RAM/Disk/Swap, Live-User, HA, Lizenzen mit Ablaufdatum, Dienste, IPsec-Tunnel). Überwachte Interfaces, Alarme für Dienste, Lizenzen, VPN, Auslastung und HA. |
| **Proxmox VE** | API-Token: Cluster/Quorum, Nodes (CPU/RAM/Root-FS/Kernel/PVE-Version/Subscription), VMs & Container mit Start/Herunterfahren/Neustart/Stopp, Storages, Backups (vzdump), SMART, ausstehende Updates; überwachte VMs. Cluster-Modus: ein Eintrag mit Ersatz-Nodes, Alarme nur einmal je Cluster. |
| **UniFi Network** | Offizielle Integration-API (API-Key, UniFi OS oder Network-App ≥ 9): Site-Auswahl, Geräte mit Status/Firmware-Updates/CPU/RAM/Uplink/Ports/Funk, Clients. |
| **Alarme** | Regeln für Offline, CPU, RAM, Disk, Load, Dienste, Container, Updates, Reboot, Zertifikatsablauf/-fehler, Job-Fehler, Netzwerk/Firewall/Proxmox/UniFi/Backup. Legen nur fest, *was* erkannt wird. |
| **Agent-Kanal** | Hosts verbinden sich selbst per WebSocket mit dem IT-Manager (keine offenen Ports/SSH nötig, ideal außerhalb des eigenen Netzes). Registrierung per Einzeiler mit Token (begrenzte Gültigkeit und Geräteanzahl, optional Freigabe und Nur-Monitoring). Updates, Skripte, Dienste, Logs, Docker, Checks, Backups, Zertifikate und Terminal laufen über den Kanal; Läufe überstehen Neustarts von Server und Agent. |
| **Sonden** | Netzwerkgeräte in anderen Netzen über den Agent eines dortigen Hosts abfragen: Ping, SNMP und Hersteller-APIs (Sophos, Proxmox, UniFi, FRITZ!Box) werden durch den Agent-Kanal geleitet – Linux- und Windows-Agent. |
| **FRITZ!Box** | TR-064: Internet-Status, öffentliche IPv4/IPv6, Download/Upload live mit Auslastung, DSL-Werte (Sync, Störabstand, Dämpfung), WLAN-Netze mit Clients, Geräte im Netz, Portfreigaben, Smart Home (DECT), Ereignisprotokoll, FRITZ!OS-Update-Prüfung; Alarme „Internet getrennt“ und „FRITZ!OS-Update“. |
| **Windows-Hosts** | Über OpenSSH (Win 10/11, Server 2019+): Monitoring per SSH oder PowerShell-Agent (geplante Aufgabe als SYSTEM), Dienste, Ereignisanzeige, PowerShell-Befehle/-Skripte, Windows-Updates suchen/installieren (als SYSTEM, auch bei Verbindungsabbruch), Neustart, Checks, Terminal. Zertifikate: Import in LocalMachine\\My, IIS-Bindung (SNI), RDP, PEM/PFX-Dateien. |
| **Checks** | Eigene Prüfungen pro Host oder Tag-Gruppe: Befehl/Skript (Nagios-kompatibel, Wert per Regex/Perfdata), systemd-Dienst, Prozess, Datei-Alter, HTTP(S), TCP-Port. Schwellwerte, Intervall, Verlauf, Kacheln in der Host-Übersicht, Alarmregel „Eigener Check nicht OK“. |
| **RSS-Feeds** | RSS-/Atom-Feeds (z.B. CERT-Bund) mit Archiv, Filter nach [NEU] und [UPDATE], Suche. Schlüsselbegriffe (Vorschläge aus den verwalteten Systemen) markieren passende Einträge und melden neue Treffer über den Alarmtyp „RSS-Schlüsselbegriff gefunden“. Gelesenes merkt sich das Konto, geräteübergreifend. |
| **Kanäle** | Microsoft Teams, Slack, Mattermost, Rocket.Chat, Discord, Google Chat, Matrix, Signal (signal-cli-rest-api), Telegram, ntfy, Gotify, Home Assistant, Browser-Push (Web Push, ohne Drittdienst), Zammad-Tickets (öffnen/kommentieren/schließen), Grafana OnCall, Webhook, Syslog, Apprise (100+ weitere Dienste). |
| **Benachrichtigungen** | Wer wird benachrichtigt: Regeln mit E-Mail-Adressen und/oder Kanälen (ntfy, Gotify, Telegram, Webhook) – gefiltert nach Typ, Host, Netzwerkgerät, Tag, Zertifikat, Schwere; Behoben-Mails, Erinnerungen, Versandprotokoll, HTML-Mails im eigenen Branding. |
| **Live-Ausführung** | Updates/Skripte laufen losgelöst auf dem Host (überleben Verbindungsabbrüche und Neustarts, automatische Wiederanbindung), Live-Ausgabe, Fortschrittsbalken mit Restzeit für apt/dnf, Sperre gegen doppelte Paket-Updates. |
| **Branding** | Name, Logos (hell/dunkel), Favicon, Akzent-/Sidebar-Farben, Schrift, Login-Seite, Fußzeile, Support-Link, ausblendbare Module, eigenes CSS – mit Live-Vorschau. |
| **Widget-API** | Lesende API-Tokens und Endpunkte (`/api/widget/*`: summary, hosts, devices, certificates, alerts) für Homepage (customapi), Home Assistant, Grafana – inkl. YAML-Generator für Homepage. |
| **Sicherheit** | Lokale Benutzer mit TOTP-2FA, Passwort vergessen per E-Mail-Link (30 min, einmalig), Einladungsmails für neue Benutzer, Passwort-Link durch Admin, Info-Mail bei Passwortänderung, Abmelden aller Sitzungen nach Änderung, OIDC/SSO (Authentik, Keycloak, …) mit Gruppen→Rollen-Mapping, Rollen viewer/operator/admin, Audit-Log, alle Secrets verschlüsselt (Fernet), SSH-Host-Key-Pinning (TOFU). |
| **Integrationen** | Ein Menüpunkt für alle Anbindungen: SMTP, Benachrichtigungskanäle, API & Widgets, Single Sign-On, SSH-/SNMP-Zugänge, DNS-Provider, Verteilziele – mit Statusübersicht. |
| **Backups** | Jobs für die IT-Manager-Konfiguration und für Server-Verzeichnisse (per SSH/tar, mit Ausschlüssen und Vorher-/Nachher-Befehl), Ziele lokal/SFTP/SMB/WebDAV (Nextcloud)/S3/E-Mail (Anhang, verschlüsselt), Cron-Zeitplan, Aufbewahrung nach Anzahl/Alter, AES-256-GCM-Verschlüsselung, Verlauf, Alarm bei Fehlern, Download und Wiederherstellung per Klick. Notfall-Entschlüsselung ohne IT-Manager: `tools/decrypt_backup.py`. |

## Host einbinden

1. **SSH-Zugänge** → neuer Zugang → „Ed25519-Schlüsselpaar generieren“ → Public Key auf dem Server in `authorized_keys` eintragen
   (oder am Host: *Einstellungen → Schlüssel per Passwort hinterlegen*).
2. Für Nicht-root-Benutzer: sudo-Passwort am Zugang hinterlegen oder `NOPASSWD` in sudoers.
3. **Hosts** → „+ Host“ → optional „Agent direkt installieren“.

Der Agent aktualisiert sich selbst, sobald der Server eine neuere Version mitbringt. Er meldet sich an die unter *Einstellungen* eingetragene URL (Standard: die URL, über die du die UI aufrufst). Erreichen die Server den IT-Manager nur über eine interne IP, dort z.B. `http://192.168.250.30:8095` setzen.

## Sophos XGS

*Administration → Backup & firmware → API*: API-Konfiguration aktivieren und die IP des IT-Manager-Hosts erlauben. Dann ein Verteilziel vom Typ „Sophos Firewall“ mit `https://<fw>:4444` anlegen. Das Zertifikat wird unter dem gewählten Namen angelegt bzw. bei Erneuerung aktualisiert und kann in WAF-Regeln, VPN usw. verwendet werden. Die Let's-Encrypt-CAs bringt die Sophos bereits mit, ein CA-Upload ist dafür nicht nötig.

## Homepage-Widget

*Verwaltung → Integrationen → API & Widgets*: Token erzeugen, Widget im Generator zusammenklicken, YAML in `services.yaml` einfügen.
Läuft Homepage in einem Container mit **Macvlan**-Netz auf demselben Host wie ein Reverse Proxy, kann es dessen LAN-IP
nicht erreichen – dann im Widget die direkte Adresse (`http://<ip>:8095`) verwenden.

## Struktur

```
backend/app/            FastAPI (routers/, services/: lego, deploy, monitor, alerts, notify, runner)
backend/agent/          itm-agent.py (Monitoring-Agent, auch für SSH-Polling genutzt)
frontend/               Vue 3 + Vite
data/                   Datenbank, ACME-Konten/Zertifikate, .secret_key  ← sichern!
```

Das Datenbankschema wird beim Start automatisch erweitert (neue Tabellen/Spalten), bestehende Daten bleiben erhalten.

API-Doku: `/api/docs`
