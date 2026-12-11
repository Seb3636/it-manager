# ---------- Frontend build
FROM node:22-alpine AS ui
WORKDIR /ui
COPY frontend/package.json ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- Windows agent (compiled .NET Framework exe, built with Mono)
FROM mono:6.12.0.182 AS winagent
WORKDIR /w
COPY backend/agent/win/ ./
RUN mcs -sdk:4.5 -target:exe -platform:anycpu -optimize+ -out:ITManagerAgent.exe \
    -r:System.dll -r:System.Core.dll -r:System.ServiceProcess.dll -r:System.Management.dll \
    Version.cs Channel.cs Snapshot.cs Tray.cs Triggers.cs Notices.cs Help.cs HelpForm.cs Agent.cs \
 && ls -l ITManagerAgent.exe

# ---------- Runtime
FROM python:3.13-slim
ARG LEGO_VERSION=5.5.2
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Berlin \
    ITM_DATA_DIR=/data ITM_STATIC_DIR=/app/static ITM_AGENT_FILE=/app/agent/itm-agent.py
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl tzdata gosu \
 && curl -fsSL "https://github.com/go-acme/lego/releases/download/v${LEGO_VERSION}/lego_v${LEGO_VERSION}_linux_$(dpkg --print-architecture).tar.gz" \
    | tar xz -C /usr/local/bin lego \
 && apt-get purge -y curl && apt-get autoremove -y && rm -rf /var/lib/apt/lists/* \
 && useradd -u 1000 -m itm && mkdir -p /data && chown itm:itm /data
WORKDIR /app
# virtual browser: a real Chromium rendered headless (Xvfb) and streamed via x11vnc -> guacd
RUN apt-get update && apt-get install -y --no-install-recommends \
      chromium xvfb x11vnc fonts-liberation fonts-noto-color-emoji fontconfig dbus-x11 \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY backend/agent ./agent
COPY --from=winagent /w/ITManagerAgent.exe ./agent/win/ITManagerAgent.exe
COPY --from=ui /ui/dist ./static
COPY docker-entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
# Versionsstempel (vom Build/Updater via --build-arg gesetzt; fehlt er -> "unknown")
ARG ITM_COMMIT=unknown
ARG ITM_BUILD_TIME=
ENV ITM_COMMIT=$ITM_COMMIT ITM_BUILD_TIME=$ITM_BUILD_TIME
# Start als root: der Entrypoint heilt die /data-Rechte und übergibt via gosu an den Dienst-User itm.
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"
ENTRYPOINT ["/entrypoint.sh"]
CMD ["uvicorn", "app.main:asgi", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-access-log"]
