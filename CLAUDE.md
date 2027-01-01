# CLAUDE.md — Arbeitskontext IT-Manager

Kontextdatenbank für die Arbeit an diesem Projekt (lädt automatisch pro Session). Ziel: ohne den
ganzen Chat genug Kontext haben, um sicher weiterzuarbeiten. Feature-Details stehen in `README.md`,
Live-API unter `/api/docs`. Tiefes Betriebswissen liegt im Memory (siehe *Memory* unten).

## Was das ist
Selbst gehostetes IT-Management-Cockpit eines deutschsprachigen IT-Dienstleisters (IT-Hilfe Hansen).
Ein Container: **FastAPI** (uvicorn, intern 8000, extern **8095**) + **SQLite** (`/data/itm.db`) +
**Vue 3 / Vite**. Überwacht & verwaltet Linux-/Windows-Hosts, Docker, Netzwerkgeräte (SNMP/Ping),
Zertifikate (ACME DNS-01 via lego), Backups, Integrationen (Sophos, Proxmox, UniFi, FRITZ!Box).
Zwei Gerätekategorien: **hosts** (SSH/Agent) und **network devices** (SNMP/Ping) — neue Features meist
für beide (Dashboard, Alarm-/Mail-Scopes, Widget-API). **Mandanten:** customers besitzen
hosts/devices/certs/enroll-tokens; Branding & Mailversand sind bewusst **global** (kein per-Kunde-Branding).

## Sprache & Kommunikation
**Immer Deutsch** mit dem Nutzer (Rolle: IT-Profi). Commit-Messages Deutsch.

## Architektur / wo liegt was
```
backend/app/            FastAPI
  main.py               App, SPA-Routing (siehe UIs), _HostDispatch (virtueller Browser)
  models.py             SQLAlchemy-Modelle (Schema)
  db.py                 migrate() ergänzt beim Start automatisch neue Spalten/Tabellen (nur additiv)
  routers/              HTTP-Endpunkte (hosts, certs, network, agent, auth, documents, backups, …)
  services/             Logik: monitor, checks, alerts, deploy (Zert-Verteilung), lego (ACME),
                        windows, agentlink, veeam, hyperv, notify, mail, backup, runner, …
  security.py           Auth (Cookie itm_session JWT), Rollen viewer/operator/admin
  crypto.py             Fernet-Verschlüsselung aller Secrets (data/.secret_key)
backend/agent/
  itm-agent.py          Linux-Agent (Python-stdlib); VERSION-Konstant; self-update
  win/*.cs              Windows-Dienst-Agent (C#), wird im Docker-Build mit Mono (mcs) kompiliert
  itm-agent.ps1         alter Windows-PowerShell-Agent (von aktueller Flotte NICHT genutzt)
frontend/               Vue 3 + Vite, Multi-Page-Build (drei SPAs)
  index.html, src/      klassische UI (v1)
  v2/index.html, v2/    moderne Kachel-UI (v2)
  app/index.html, app/  Handy-App (PWA) unter /app
android/                Android-App (Kotlin), zeigt /app des Servers; Bau und Signatur: android/README.md
data/                   DB, ACME-Konten/Zertifikate, .secret_key, branding  ← NIE committen, sichern!
Dockerfile              Build: ui (vite) + winagent (mono mcs) + runtime (python, chromium)
compose.yaml            it-manager (8095:8000) + guacd (Remote-Desktop, internes Netz)
tools/decrypt_backup.py Notfall-Entschlüsselung von Backups ohne IT-Manager
```

## Die zwei Oberflächen (Stand 2026-11-26)
- **v2 (modern) ist Standard unter `/`** — Router-Base `/`, Entry `v2/index.html`.
- **Klassisch (v1) unter `/classic`** — Router-Base `/classic`, Entry `index.html`.
- Serving in `main.py`: Pfade unter `classic/` → klassische App, alles andere → v2. Beide teilen API &
  Login-Cookie. v2 ist der Fokus für neue Features; klassisch wird mitgepflegt (Alarm-Regeln etc.).
- Interne Navigation nutzt router-links/`router.push` (relativ zur Base). **Harte** Querlinks v2→klassisch
  müssen `/classic/...` sein; v2-eigene Popups (Terminal/Bildschirm) laufen unter `/terminal/:id` bzw. `/screen/:id`.
- **Aufbau von v2:** Die Seitenleiste hat wenige Bereiche, die Seiten eines Bereichs sind Reiter. Beides steht in `frontend/v2/nav.js`;
  neue Seiten dort als Reiter eintragen, nicht als eigenen Punkt in der Leiste. Einstellungen kommen als Zeile in `Settings.vue` (`ITEMS`).
  Listen sind einzeilig (`.rows`/`.trow` in `app.css`), Farbe nur bei Problemen, Nebenaktionen in `components/Menu.vue`. Keine Emojis.
  Die Detailseiten von Hosts und Geräten bleiben auf Hansens Wunsch, wie sie sind (dort schmale Leiste, damit die Breite gleich bleibt).
- **Monitoring-Screen `/dashboard`** (v2, `MonitorScreen.vue`): reiner Statusschirm für Wanddisplays, ohne
  App-Chrome (`meta.bare`), auto-scrollend. Zugang per angemeldeter Sitzung ODER per API-Token als Kiosk
  (`/dashboard?key=itm_…`, `meta.kiosk`): Key wird lokal gespeichert + aus der URL entfernt, Daten über
  `GET /api/widget/dashboard` und Live-WS `/api/ws?key=…` (beides read-only, alle Kunden). Token in „API &
  Widgets" (`ApiToken`, [[it-manager-project]]).
- **Handy-App `/app`** (`frontend/app/`): schlanke PWA für unterwegs (Lage, Geräte, Tickets), eigenes Manifest
  (`/app.webmanifest`) und eigener Push-Bereich (`/sw.js?app=1`, Scope `/app`). Nutzt `v2/api.js` und `v2/store.js` mit;
  `app/data.js` hält den gemeinsamen Datenstand aus `/api/dashboard`. Alles Weitere verlinkt auf v2. Keine Emojis.
  Breite Fenster (`app/layout.js`): ab 600 px Leiste links, ab 900 px Liste und Detail nebeneinander (`App.vue`, `LISTS`).
- **Android-App** (`android/`): Hülle um `/app`, Oberfläche kommt immer vom Server. Nur Änderungen an `android/` brauchen eine neue APK.
  Brücke `CockpitNative` in `app/native.js` und `MainActivity.kt`: neue Nachrichtentypen auf beiden Seiten ergänzen, ältere APKs antworten mit Fehler.
  Push ist normales Web-Push (Abo über die Play-Dienste), `services/webpush.py` behandelt es wie einen Browser.
- v2 lädt `/api` über `frontend/v2/api.js` (setzt `/api` voran); Prefix-Fallen siehe Memory [[v2-api-path-gotchas]].

## Agenten & Self-Update
- Hosts verbinden sich per WebSocket-Kanal (`agentlink`) oder werden per SSH gepollt.
- **Linux-Agent** `backend/agent/itm-agent.py`: `VERSION`-Konstante. Self-update, wenn der Server eine
  neuere Version ausliefert (`/api/agent/script`). GPU-Auslastung: NVIDIA via nvidia-smi, Intel via
  `intel_gpu_top` (Agent installiert intel-gpu-tools bei Bedarf selbst, braucht root/CAP_PERFMON).
- **Windows-Dienst-Agent** `backend/agent/win/*.cs` (läuft als SYSTEM in Session 0): Version in
  `win/Version.cs` (`Ver.V`). Wird im Docker-Build mit `mcs` zu `ITManagerAgent.exe` kompiliert und per
  `/api/agent/win-agent.exe` ausgeliefert; self-update per Versionsvergleich. **Alle aktuellen
  Windows-Clients fahren diesen Dienst-Agenten**, nicht die `.ps1`.
  - GPU: WMI-Perf-Klassen liefern in Session 0 leer → Fallback **PDH mit `PdhAddEnglishCounter`**
    (locale-unabhängig). Für NVIDIA zusätzlich nvidia-smi; Auslastung = max(PDH, nvidia-smi).
- Agent-Änderung ausrollen = `win/Version.cs` bzw. Linux-`VERSION` erhöhen, Image neu bauen, deployen →
  Clients aktualisieren sich beim nächsten Report selbst.

## Build & Deploy (immer so)
1. **Deploy-Guard**: nur deployen, wenn **keine** laufenden Läufe: `job_runs`/`backup_runs` mit
   `status='running'` == 0 (sonst würde `up -d` sie abbrechen). Vorher UND nach dem Build prüfen.
2. `docker compose build it-manager` (baut Vite-UI, kompiliert Windows-Agent via mono, Runtime-Image).
3. Deploy-Guard erneut → `docker compose up -d it-manager`.
4. Auf `healthy` warten (`docker inspect -f '{{.State.Health.Status}}' it-manager`).
- **Selbst-Update** (`services/update.py`): der Updater-Container muss das Repo unter dem **Host-Pfad** mounten, sonst zeigt
  `./data` ins Leere und der neue Container startet mit leerer Datenbank.
  Start läuft im Hintergrund; `frontend/v2/update.js` fragt den Stand ab und meldet das Ergebnis. Änderungen am Updater wirken
  erst beim übernächsten Update, weil immer die noch laufende Version das Update ausführt.
- Schema-Migrationen: keine — `db.migrate()` ergänzt Spalten/Tabellen automatisch beim Start.

## Harte Regeln / Konventionen
- **Nach Änderungen selbst committen UND nach GitHub pushen** (HTTPS). `gh` liegt in `~/.local/bin`
  (`PATH=$HOME/.local/bin:$PATH`). Deutsche Commit-Message; Attributionszeilen (Co-Authored-By +
  Claude-Session) kommen pro Session aus dem system-reminder — nicht erfinden. Siehe [[auto-commit-push]].
- **Nie committen:** `data/` und `.env` (enthalten DB/Secrets). Vor jedem Commit **Secret-Scan** des Diffs.
- Nutzer-Infos/Zugangsdaten/E-Mail sind **privat** — nie exponieren, nie an externe Dienste senden.
- **Vor dem Anlegen im Live-System** nach vorhandenen Einträgen suchen (keine Duplikate). [[check-existing-before-create]]
- **Keine Updates/Neustarts auf Kundenmaschinen auslösen.** Last auf Live-Netzgeräten minimal halten
  (ein D-Link EH-SW01 ist unter SNMP-Polling abgestürzt). [[fragile-network-devices]]
- Website-/Security-Scans passiv/read-only.

## Umgebung (Betrieb)
- Läuft auf Host **HANSEN-SRV02** (192.168.250.30) neben mailcow/pihole/technitium. **Kein sudo auf SRV02.**
  Agent-Update-Läufe auf dem Self-Host halten docker-Pakete + NEEDRESTART_SUSPEND zurück (sonst fiel schon
  Mail-IP .31 aus). Details & Mail-Checks: [[srv02-host-facts]].
- **GOTCHA:** `docker compose exec it-manager python …` für Agent-/Probe-Aufrufe scheitert mit
  „Agent … ist nicht verbunden" — die `agentlink`-Registry lebt nur im uvicorn-Worker, nicht im exec-Prozess.
  Live-Aktionen über die laufende App auslösen (HTTP-Endpoint / Button / Scheduler), nicht per exec.
- DB/Snapshots read-only prüfen: `docker compose exec -T it-manager python -c "import sqlite3; …('/data/itm.db')"`.
- Repo: `https://github.com/Seb3636/it-manager` (privat).

## Zertifikats-Verteilziele (`services/deploy.py`, HANDLERS)
`sftp`, `windows`, `sophos`, `proxmox`, `npm`, `webhook`, `homeassistant`. Neuer Typ = Handler-Funktion +
in `HANDLERS` registrieren (taucht dann automatisch in `/certs/options` auf) + UI-Formular in
`frontend/v2/views/CertTargets.vue` UND `frontend/src/views/Targets.vue` (TYPES/DEFAULTS/Formular/Zeile).
`homeassistant` legt fullchain.pem/privkey.pem per SSH ins `/ssl` und startet HA Core neu (nutzt SFTP-Engine).

## Memory (tiefes Betriebswissen, pro Session relevant geladen)
Dateien in `~/.claude/projects/-opt-stacks-IT-Manager/memory/` (Index: `MEMORY.md`):
`it-manager-project` (Ziele/Architektur), `srv02-host-facts` (Host, Mail, exec-Gotcha),
`v2-live-actions` (Host-/Netz-Steuerung in v2, Muster + Infra-Gotchas), `v2-api-path-gotchas`,
`auto-commit-push`, `check-existing-before-create`, `fragile-network-devices`, `host-kind-offline`,
`pdf-export`, `veeam-integration`. Neues dauerhaftes Wissen dort ablegen (nicht in CLAUDE.md aufblähen).
