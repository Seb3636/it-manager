#!/bin/sh
# Startet als root, macht /data für den Dienst-User (itm, uid 1000) beschreibbar und übergibt dann via gosu an itm.
# Hintergrund: der Bind-Mount ./data kann dem Host-root bzw. einer fremden uid gehören (Erststart oder uid-Drift) –
# dann kann itm den .secret_key / die DB nicht schreiben und der Container crasht. Hier wird das einmalig geheilt.
set -e

DATA="${ITM_DATA_DIR:-/data}"
mkdir -p "$DATA"

if [ "$(id -u)" = "0" ]; then
    # /data dem Dienst-User geben, aber nur wenn nötig (rekursiv nur im kaputten Zustand – sonst unnötig teuer).
    if [ "$(stat -c '%u' "$DATA" 2>/dev/null)" != "1000" ]; then
        echo "entrypoint: heile Besitzrechte von $DATA (-> itm)" >&2
        chown -R itm:itm "$DATA" 2>/dev/null || chown itm:itm "$DATA" 2>/dev/null || true
    fi

    # Docker-Socket (Self-Update) für itm zugänglich machen – unabhängig von der GID auf dem Host.
    if [ -S /var/run/docker.sock ]; then
        DGID="$(stat -c '%g' /var/run/docker.sock 2>/dev/null || echo '')"
        if [ -n "$DGID" ] && [ "$DGID" != "0" ]; then
            getent group "$DGID" >/dev/null 2>&1 || groupadd -g "$DGID" dockerhost 2>/dev/null || true
            GNAME="$(getent group "$DGID" 2>/dev/null | cut -d: -f1)"
            [ -n "$GNAME" ] && usermod -aG "$GNAME" itm 2>/dev/null || true
        fi
    fi

    exec gosu itm "$@"
fi

# Bereits unprivilegiert gestartet: direkt ausführen.
exec "$@"
