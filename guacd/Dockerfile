# guacd with H.264 for the RDP Graphics Pipeline.
# The official image (1.5.5/1.6.0) builds FreeRDP without H.264 and never offers AVC420 – KDE's krdp (Plasma Wayland)
# requires exactly that and refuses the connection otherwise. Debian's FreeRDP 2 is built with ffmpeg; guacd only has to
# announce H.264 (GfxH264), which the patch below does. GFX itself stays opt-in per connection (disable-gfx), so
# Windows connections behave as before.
ARG GUAC_VERSION=1.6.0

FROM debian:bookworm-slim AS build
ARG GUAC_VERSION
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential autoconf automake libtool pkg-config curl ca-certificates \
      libcairo2-dev libjpeg62-turbo-dev libpng-dev libwebp-dev uuid-dev libssl-dev \
      freerdp2-dev libvncserver-dev libpulse-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN curl -fsSL https://archive.apache.org/dist/guacamole/${GUAC_VERSION}/source/guacamole-server-${GUAC_VERSION}.tar.gz | tar xz --strip-components=1
# announce H.264 (AVC420) whenever the graphics pipeline is enabled
RUN sed -i 's/^\( *\)rdp_settings->RemoteFxCodec = TRUE;/&\n\1rdp_settings->GfxH264 = TRUE;/' src/protocols/rdp/settings.c \
    && sed -i 's/^\( *\)freerdp_settings_set_bool(rdp_settings, FreeRDP_RemoteFxCodec, TRUE);/&\n\1freerdp_settings_set_bool(rdp_settings, FreeRDP_GfxH264, TRUE);/' src/protocols/rdp/settings.c \
    && test "$(grep -c GfxH264 src/protocols/rdp/settings.c)" = 2
RUN ./configure --prefix=/opt/guacamole --disable-guacenc --disable-guaclog --disable-kubernetes --without-ssh --without-telnet \
      --without-libavcodec --without-libavformat --without-libavutil --without-libswscale --disable-static \
    && make -j"$(nproc)" && make install

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      libcairo2 libjpeg62-turbo libpng16-16 libwebp7 libuuid1 libssl3 libfreerdp2-2 libfreerdp-client2-2 libwinpr2-2 \
      libvncclient1 libpulse0 fonts-dejavu-core fonts-liberation netcat-openbsd ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/guacamole /opt/guacamole
# guacd's own FreeRDP plugins (guacai, guac-common-svc) are installed into FreeRDP's plugin directory
COPY --from=build /usr/lib/x86_64-linux-gnu/freerdp2/ /usr/lib/x86_64-linux-gnu/freerdp2/
ENV LD_LIBRARY_PATH=/opt/guacamole/lib LC_ALL=C.UTF-8
RUN useradd --system --create-home --shell /usr/sbin/nologin guacd && ldd /opt/guacamole/sbin/guacd /opt/guacamole/lib/libguac-client-rdp.so | grep -q "not found" && exit 1 || true
USER guacd
EXPOSE 4822
HEALTHCHECK --interval=5m --timeout=5s CMD nc -z 127.0.0.1 4822 || exit 1
ENTRYPOINT ["/bin/sh", "-c", "exec /opt/guacamole/sbin/guacd -f -b 0.0.0.0 -L \"${LOG_LEVEL:-info}\""]
