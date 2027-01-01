# Everything a TPCloud server runs, without Docker on the server: packed into runtime.tar.zst,
# which the tpcloud binary carries inside. Built by cli/build-runtime.sh from a context holding the
# tracked files of tpcloud/ and tphome/ next to this file. Docker is only needed here, to build.
#
#   runtime/
#     python/            a portable CPython (python-build-standalone)
#     py/{auth,store,home}/   each service's pinned packages (pip --target)
#     code/{auth,store,home}/ each service's code
#     web/<app>/         the web apps, built (setup/: the page of a host not set up yet)
#     bin/               caddy, mosquitto, cloudflared, ffmpeg, ffprobe, rsync, and for disks
#                        btrfs, mkfs.btrfs, cryptsetup, smartctl (static)
#     Caddyfile, mosquitto.conf

ARG PY_RELEASE=20261110
ARG PY_VERSION=3.12.16
ARG CADDY_VERSION=2.11.9
ARG CLOUDFLARED_VERSION=2026.11.0
ARG MOSQUITTO_VERSION=2.1.2
ARG RSYNC_VERSION=3.5.2
ARG FFMPEG_VERSION=8.0
ARG ZIMG_VERSION=3.0.6
ARG X264_COMMIT=b35605ace3ddf7c1a5d67a2eb553f034aef41d55
ARG BTRFS_VERSION=6.14
ARG CRYPTSETUP_VERSION=2.7.5
ARG JSONC_VERSION=0.18
ARG SMARTMONTOOLS_VERSION=7.5
# SHA-256 of every download, checked before it's unpacked: a changed or tampered file stops the
# build instead of ending up in the release. Changing a version above means updating its sum here
# (`curl -fsSL <url> | shasum -a 256`; Python's and Caddy's are also published with their releases).
# Every download retries a few times, spaced out: upstream servers (VideoLAN, samba.org) answer
# 429/503 to GitHub's runners now and then, and one refusal used to fail a whole release.
ARG MOSQUITTO_SHA256=fd905380691ac65ea5a93779e8214941829e3d6e038d5edff9eac5fd74cbed02
ARG RSYNC_SHA256=a10d591825251e070f74c98df3daad195def4ed81b4a2de16169026aea33f6c8
ARG ZIMG_SHA256=be89390f13a5c9b2388ce0f44a5e89364a20c1c57ce46d382b1fcc3967057577
ARG X264_SHA256=cd71a7515b0e9a012e1ac9b1f8415bebcaf6fc97d4db32286642ac4c0fbe24f9
ARG FFMPEG_SHA256=b2751fccb6cc4c77708113cd78b561059b6fa904b24162fa0be2d60273d27b8e
ARG BTRFS_SHA256=df5ab804fcb36e291c42ad8361f801ad1e10241b43bd304fe50ce3df9e7e3da1
ARG CRYPTSETUP_SHA256=d2be4395b8f503b0ebf4b2d81db90c35a97050a358ee21fe62a0dfb66e5d5522
ARG JSONC_SHA256=876ab046479166b869afc6896d288183bbc0e5843f141200c677b3e8dfb11724
ARG SMARTMONTOOLS_SHA256=690b83ca331378da9ea0d9d61008c4b22dde391387b9bbad7f29387f2595f76e
ARG PY_SHA256_arm64=b6a41defec4975d94b4ff1950236e7383e5c02ba40ea48c9ec33c66087a35aab
ARG PY_SHA256_amd64=6a9e62dad033790aef722dbd370e0ce76ce17b73627ba3ae679f537049350b39
ARG CADDY_SHA256_arm64=5e377cff994fc9362a6fcf695c53f226cfca3a3ef85bd3a3687cf252d6310165
ARG CADDY_SHA256_amd64=5b8cb7faf8726a2028ad96a66e54e6e81e8f361bc6175e5d22bbd997cc5177fb
ARG CLOUDFLARED_SHA256_arm64=abe54a006acf9faf2d19ee9d953cb0d0804e92f59c5382a162e57b84d086f56f
ARG CLOUDFLARED_SHA256_amd64=51f7c68b57ed7269164075d7e789efce5b59355982f06392deeb037d982a51fd

# ── Mosquitto, static (no TLS, websockets or plugins: the switches speak plain MQTT on the LAN) ──
FROM alpine:3.22 AS mosquitto
ARG MOSQUITTO_VERSION
ARG MOSQUITTO_SHA256
RUN apk add --no-cache build-base cmake curl linux-headers cjson-dev cjson-static
RUN curl -fsSL --retry 4 --retry-all-errors --retry-delay 10 -o /tmp/src.tar.gz https://mosquitto.org/files/source/mosquitto-${MOSQUITTO_VERSION}.tar.gz \
 && echo "${MOSQUITTO_SHA256}  /tmp/src.tar.gz" | sha256sum -c - && tar -xzf /tmp/src.tar.gz -C /tmp
WORKDIR /tmp/mosquitto-${MOSQUITTO_VERSION}
# musl has getrandom(), but 2.1 only looks for it through glibc's version macro.
RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
      -DWITH_TLS=OFF -DWITH_TLS_PSK=OFF -DWITH_WEBSOCKETS=OFF -DWITH_STATIC_LIBRARIES=ON \
      -DWITH_CLIENTS=OFF -DWITH_APPS=OFF -DWITH_PLUGINS=OFF -DWITH_DOCS=OFF -DWITH_TESTS=OFF \
      -DWITH_CTRL_SHELL=OFF -DWITH_SRV=OFF -DCJSON_LIBRARY=/usr/lib/libcjson.a \
      "-DCMAKE_C_FLAGS=-DHAVE_GETRANDOM=1 -include sys/random.h" -DCMAKE_EXE_LINKER_FLAGS=-static \
 && cmake --build build --target mosquitto -j"$(nproc)" \
 && strip build/src/mosquitto && cp build/src/mosquitto /mosquitto \
 && /mosquitto -h | head -1

# ── rsync, static (Store's backup) ──
FROM alpine:3.22 AS rsync
ARG RSYNC_VERSION
ARG RSYNC_SHA256
RUN apk add --no-cache build-base curl perl acl-dev acl-static attr-dev popt-dev popt-static zlib-dev zlib-static
# The project's GitHub release first (the same file, same checksum), samba.org if that fails:
# samba.org was down for hours on Nov 25 2026 and held a release up.
RUN { curl -fsSL --retry 4 --retry-all-errors --retry-delay 10 -o /tmp/src.tar.gz https://github.com/RsyncProject/rsync/releases/download/v${RSYNC_VERSION}/rsync-${RSYNC_VERSION}.tar.gz \
      || curl -fsSL --retry 4 --retry-all-errors --retry-delay 10 -o /tmp/src.tar.gz https://download.samba.org/pub/rsync/src/rsync-${RSYNC_VERSION}.tar.gz; } \
 && echo "${RSYNC_SHA256}  /tmp/src.tar.gz" | sha256sum -c - && tar -xzf /tmp/src.tar.gz -C /tmp
WORKDIR /tmp/rsync-${RSYNC_VERSION}
RUN ./configure --disable-openssl --disable-xxhash --disable-zstd --disable-lz4 --disable-md2man --disable-idn \
      LDFLAGS="-static" >/dev/null \
 && make -j"$(nproc)" >/dev/null && strip rsync && cp rsync /rsync && /rsync --version | head -1

# ── Disks: what the setup needs to make a storage pool (Btrfs, optionally on LUKS) and check its
#    disks' health, so a machine doesn't need any of it installed. All static. Alpine's static
#    libblkid needs libeconf, which its pkg-config file doesn't say: added by hand to the links. ──
FROM alpine:3.22 AS btrfs
ARG BTRFS_VERSION
ARG BTRFS_SHA256
RUN apk add --no-cache build-base curl linux-headers util-linux-dev util-linux-static zlib-dev zlib-static lzo-dev zstd-dev zstd-static e2fsprogs-dev libeconf-dev pkgconf
# kernel.org's mirrors drop a connection now and then (two releases failed on it): retried, then
# the same file from its other hosts; the checksum is what decides.
RUN for host in mirrors.edge.kernel.org cdn.kernel.org www.kernel.org; do \
      curl -fsSL --retry 4 --retry-all-errors --retry-delay 3 -o /tmp/src.tar.xz https://$host/pub/linux/kernel/people/kdave/btrfs-progs/btrfs-progs-v${BTRFS_VERSION}.tar.xz && break; \
    done \
 && echo "${BTRFS_SHA256}  /tmp/src.tar.xz" | sha256sum -c - && tar -xJf /tmp/src.tar.xz -C /tmp
WORKDIR /tmp/btrfs-progs-v${BTRFS_VERSION}
RUN ./configure --disable-documentation --disable-python --disable-libudev --disable-convert --disable-zoned --disable-backtrace >/dev/null \
 && make -j"$(nproc)" btrfs.static mkfs.btrfs.static STATIC_LIBS_COMP="-lzstd -llzo2 -lz -leconf" >/dev/null \
 && strip btrfs.static mkfs.btrfs.static && cp btrfs.static /btrfs && cp mkfs.btrfs.static /mkfs.btrfs && /btrfs --version

FROM alpine:3.22 AS cryptsetup
ARG CRYPTSETUP_VERSION
ARG CRYPTSETUP_SHA256
ARG JSONC_VERSION
ARG JSONC_SHA256
RUN apk add --no-cache build-base curl cmake linux-headers util-linux-dev util-linux-static lvm2-dev device-mapper-static popt-dev popt-static openssl-dev openssl-libs-static argon2-dev argon2-static libeconf-dev pkgconf
# json-c has no static library in Alpine.
RUN curl -fsSL --retry 4 --retry-all-errors --retry-delay 10 -o /tmp/jsonc.tar.gz https://s3.amazonaws.com/json-c_releases/releases/json-c-${JSONC_VERSION}.tar.gz \
 && echo "${JSONC_SHA256}  /tmp/jsonc.tar.gz" | sha256sum -c - && tar -xzf /tmp/jsonc.tar.gz -C /tmp \
 && cmake -S /tmp/json-c-${JSONC_VERSION} -B /tmp/json-c-build -DBUILD_SHARED_LIBS=OFF -DBUILD_STATIC_LIBS=ON -DCMAKE_INSTALL_PREFIX=/usr -DCMAKE_BUILD_TYPE=Release -DDISABLE_EXTRA_LIBS=ON >/dev/null \
 && cmake --build /tmp/json-c-build -j"$(nproc)" >/dev/null && cmake --install /tmp/json-c-build >/dev/null
RUN for host in www.kernel.org cdn.kernel.org mirrors.edge.kernel.org; do \
      curl -fsSL --retry 4 --retry-all-errors --retry-delay 3 -o /tmp/src.tar.xz https://$host/pub/linux/utils/cryptsetup/v${CRYPTSETUP_VERSION%.*}/cryptsetup-${CRYPTSETUP_VERSION}.tar.xz && break; \
    done \
 && echo "${CRYPTSETUP_SHA256}  /tmp/src.tar.xz" | sha256sum -c - && tar -xJf /tmp/src.tar.xz -C /tmp
WORKDIR /tmp/cryptsetup-${CRYPTSETUP_VERSION}
RUN LIBS=-leconf ./configure --enable-static-cryptsetup --disable-asciidoc --disable-ssh-token --disable-nls --disable-external-tokens \
      --disable-veritysetup --disable-integritysetup --with-crypto_backend=openssl --enable-libargon2 >/dev/null \
 && make -j"$(nproc)" cryptsetup.static >/dev/null && strip cryptsetup.static && cp cryptsetup.static /cryptsetup && /cryptsetup --version

FROM alpine:3.22 AS smartctl
ARG SMARTMONTOOLS_VERSION
ARG SMARTMONTOOLS_SHA256
RUN apk add --no-cache build-base curl linux-headers
RUN curl -fsSL --retry 4 --retry-all-errors --retry-delay 10 -o /tmp/src.tar.gz https://github.com/smartmontools/smartmontools/releases/download/RELEASE_${SMARTMONTOOLS_VERSION%.*}_${SMARTMONTOOLS_VERSION#*.}/smartmontools-${SMARTMONTOOLS_VERSION}.tar.gz \
 && echo "${SMARTMONTOOLS_SHA256}  /tmp/src.tar.gz" | sha256sum -c - && tar -xzf /tmp/src.tar.gz -C /tmp
WORKDIR /tmp/smartmontools-${SMARTMONTOOLS_VERSION}
RUN ./configure LDFLAGS=-static --without-libsystemd --without-nvme-devicescan >/dev/null \
 && make -j"$(nproc)" smartctl >/dev/null && strip smartctl && cp smartctl /smartctl && /smartctl --version | head -1

# ── ffmpeg and ffprobe, static, with only what Store uses (~10 MB each instead of ~125): read
#    iPhone HEVC/H.264 clips, tone-map HDR with zscale, write JPEG posters and H.264/AAC previews ──
FROM alpine:3.22 AS ffmpeg
ARG FFMPEG_VERSION
ARG ZIMG_VERSION
ARG X264_COMMIT
ARG FFMPEG_SHA256
ARG ZIMG_SHA256
ARG X264_SHA256
RUN apk add --no-cache build-base nasm curl pkgconf autoconf automake libtool linux-headers bash xz git
WORKDIR /tmp
RUN curl -fsSL --retry 4 --retry-all-errors --retry-delay 10 -o zimg.tar.gz https://github.com/sekrit-twc/zimg/archive/refs/tags/release-${ZIMG_VERSION}.tar.gz \
 && echo "${ZIMG_SHA256}  zimg.tar.gz" | sha256sum -c - && tar -xzf zimg.tar.gz \
 && cd zimg-release-${ZIMG_VERSION} && ./autogen.sh >/dev/null 2>&1 \
 && ./configure --enable-static --disable-shared --prefix=/usr/local >/dev/null && make -j"$(nproc)" >/dev/null && make install >/dev/null
# A fixed commit of x264's stable branch (the branch itself moves). VideoLAN's server turns
# GitHub's runners away with 429 at busy times: a few spaced tries, then the same commit from
# GitHub's mirror (git checks it's exactly that commit).
RUN if curl -fsSL --retry 4 --retry-all-errors --retry-delay 15 -o x264.tar.gz https://code.videolan.org/videolan/x264/-/archive/${X264_COMMIT}/x264-${X264_COMMIT}.tar.gz \
      && echo "${X264_SHA256}  x264.tar.gz" | sha256sum -c -; then tar -xzf x264.tar.gz; \
    else rm -rf x264-${X264_COMMIT} && git clone --quiet https://github.com/mirror/x264.git x264-${X264_COMMIT} \
      && git -C x264-${X264_COMMIT} checkout --quiet ${X264_COMMIT} \
      && test "$(git -C x264-${X264_COMMIT} rev-parse HEAD)" = "${X264_COMMIT}"; fi \
 && cd x264-${X264_COMMIT} && ./configure --enable-static --disable-cli --enable-pic --prefix=/usr/local >/dev/null \
 && make -j"$(nproc)" >/dev/null && make install >/dev/null
RUN curl -fsSL --retry 4 --retry-all-errors --retry-delay 10 -o ffmpeg.tar.xz https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz \
 && echo "${FFMPEG_SHA256}  ffmpeg.tar.xz" | sha256sum -c - && tar -xJf ffmpeg.tar.xz && cd ffmpeg-${FFMPEG_VERSION} \
 && PKG_CONFIG_PATH=/usr/local/lib/pkgconfig ./configure --prefix=/usr/local \
      --disable-everything --disable-autodetect --disable-doc --disable-network --disable-debug --disable-ffplay \
      --enable-static --disable-shared --pkg-config-flags=--static --extra-ldflags=-static \
      --enable-gpl --enable-libx264 --enable-libzimg \
      --enable-protocol=file,pipe \
      --enable-demuxer=mov,matroska,avi,mpegts,image2,mjpeg,mp3,wav,aac \
      --enable-decoder=hevc,h264,mpeg4,vp8,vp9,mjpeg,png,prores,aac,mp3,pcm_s16le,pcm_s24le,ac3,eac3,opus,alac \
      --enable-parser=hevc,h264,aac,mjpeg,mpeg4video,vp8,vp9,ac3,opus \
      --enable-encoder=libx264,aac,mjpeg \
      --enable-muxer=mp4,image2,mjpeg,null \
      --enable-filter=zscale,tonemap,scale,format,fps,null,anull,aformat,aresample,setsar,setpts,copy \
      --enable-bsf=hevc_mp4toannexb,h264_mp4toannexb,aac_adtstoasc >/dev/null \
 && make -j"$(nproc)" >/dev/null 2>&1 && strip ffmpeg ffprobe && cp ffmpeg ffprobe / && /ffmpeg -version | head -1

# ── The web apps ──
FROM node:20-alpine AS web
WORKDIR /src
# Exact dependency versions from each app's package-lock.json (npm ci refuses a lockfile out of step
# with package.json), so a release never picks up a package version nobody looked at.
COPY tpcloud/web ./
RUN for app in login accounts cloud home store photos share setup trust brain machines kit; do \
      (cd $app && npm ci --no-audit --no-fund --loglevel=error && npm run build >/dev/null) || exit 1; \
    done

# ── Python and every service's packages ──
FROM debian:bookworm-slim AS python
ARG TARGETARCH
ARG PY_RELEASE
ARG PY_VERSION
ARG PY_SHA256_arm64
ARG PY_SHA256_amd64
RUN apt-get update -qq && apt-get install -qq -y --no-install-recommends curl ca-certificates >/dev/null
RUN arch=$([ "$TARGETARCH" = arm64 ] && echo aarch64 || echo x86_64) \
 && sum=$([ "$TARGETARCH" = arm64 ] && echo "$PY_SHA256_arm64" || echo "$PY_SHA256_amd64") \
 && curl -fsSL --retry 4 --retry-all-errors --retry-delay 10 -o /tmp/py.tar.gz "https://github.com/astral-sh/python-build-standalone/releases/download/${PY_RELEASE}/cpython-${PY_VERSION}+${PY_RELEASE}-${arch}-unknown-linux-gnu-install_only_stripped.tar.gz" \
 && echo "$sum  /tmp/py.tar.gz" | sha256sum -c - && tar -xzf /tmp/py.tar.gz -C /opt && rm /tmp/py.tar.gz
COPY tpcloud/services/auth/requirements.txt /req/auth.txt
COPY tpcloud/services/store/requirements.txt /req/store.txt
COPY tpcloud/services/brain/requirements.txt /req/brain.txt
COPY tpcloud/services/machines/requirements.txt /req/machines.txt
COPY tphome/api/requirements.txt /req/home.txt
# Binary wheels only: nothing gets compiled on the way, so what's packed is what pip downloaded.
RUN for svc in auth store home brain machines; do \
      /opt/python/bin/python3 -m pip install -q --no-compile --only-binary=:all: --target /opt/py/$svc -r /req/$svc.txt || exit 1; \
    done && find /opt/py -name "__pycache__" -prune -exec rm -rf {} +

# ── Assemble ──
FROM debian:bookworm-slim AS assemble
ARG TARGETARCH
ARG CADDY_VERSION
ARG CLOUDFLARED_VERSION
ARG CADDY_SHA256_arm64
ARG CADDY_SHA256_amd64
ARG CLOUDFLARED_SHA256_arm64
ARG CLOUDFLARED_SHA256_amd64
RUN apt-get update -qq && apt-get install -qq -y --no-install-recommends curl ca-certificates zstd binutils python3 >/dev/null
WORKDIR /runtime/bin
RUN caddy_sum=$([ "$TARGETARCH" = arm64 ] && echo "$CADDY_SHA256_arm64" || echo "$CADDY_SHA256_amd64") \
 && cf_sum=$([ "$TARGETARCH" = arm64 ] && echo "$CLOUDFLARED_SHA256_arm64" || echo "$CLOUDFLARED_SHA256_amd64") \
 && curl -fsSL --retry 4 --retry-all-errors --retry-delay 10 -o /tmp/caddy.tar.gz "https://github.com/caddyserver/caddy/releases/download/v${CADDY_VERSION}/caddy_${CADDY_VERSION}_linux_${TARGETARCH}.tar.gz" \
 && echo "$caddy_sum  /tmp/caddy.tar.gz" | sha256sum -c - && tar -xzf /tmp/caddy.tar.gz caddy && rm /tmp/caddy.tar.gz \
 && curl -fsSL --retry 4 --retry-all-errors --retry-delay 10 -o cloudflared "https://github.com/cloudflare/cloudflared/releases/download/${CLOUDFLARED_VERSION}/cloudflared-linux-${TARGETARCH}" \
 && echo "$cf_sum  cloudflared" | sha256sum -c - && chmod +x cloudflared
COPY --from=ffmpeg /ffmpeg /ffprobe ./
COPY --from=mosquitto /mosquitto ./mosquitto
COPY --from=rsync /rsync ./rsync
COPY --from=btrfs /btrfs /mkfs.btrfs ./
COPY --from=cryptsetup /cryptsetup ./cryptsetup
COPY --from=smartctl /smartctl ./smartctl
COPY --from=python /opt/python /runtime/python
COPY --from=python /opt/py /runtime/py
COPY --from=web /src/login/dist /runtime/web/login
COPY --from=web /src/accounts/dist /runtime/web/accounts
COPY --from=web /src/cloud/dist /runtime/web/cloud
COPY --from=web /src/home/dist /runtime/web/home
COPY --from=web /src/store/dist /runtime/web/store
COPY --from=web /src/photos/dist /runtime/web/photos
COPY --from=web /src/share/dist /runtime/web/share
COPY --from=web /src/setup/dist /runtime/web/setup
COPY --from=web /src/trust/dist /runtime/web/trust
COPY --from=web /src/brain/dist /runtime/web/brain
COPY --from=web /src/machines/dist /runtime/web/machines
COPY --from=web /src/kit/dist /runtime/web/ui
COPY tpcloud/services/auth/app /runtime/code/auth
COPY tpcloud/services/store/app /runtime/code/store/app
COPY tpcloud/services/brain/app /runtime/code/brain/app
COPY tpcloud/services/machines/app /runtime/code/machines/app
COPY tphome/api/app /runtime/code/home
COPY tpcloud/services/gateway/Caddyfile /runtime/Caddyfile
# Slimmer: stdlib parts no service uses, unneeded symbols in the packages' native libraries, and
# every file the services' packages share stored once (hard links, which tar keeps).
RUN rm -rf /runtime/python/lib/python3.12/ensurepip /runtime/python/lib/python3.12/idlelib \
      /runtime/python/lib/python3.12/tkinter /runtime/python/lib/python3.12/turtledemo \
      /runtime/python/lib/python3.12/test /runtime/python/lib/python3.12/lib2to3 \
      /runtime/python/lib/python3.12/site-packages/pip* /runtime/python/lib/libtcl* /runtime/python/lib/libtk* \
      /runtime/python/lib/tcl* /runtime/python/lib/tk* \
 && find /runtime/py -name "*.so*" -type f -exec strip --strip-unneeded {} + 2>/dev/null; \
    python3 - <<'PY'
import hashlib, os
seen = {}
for root, _, files in os.walk("/runtime/py"):
    for name in sorted(files):
        path = os.path.join(root, name)
        if os.path.islink(path):
            continue
        with open(path, "rb") as f:
            key = (os.path.getsize(path), hashlib.sha256(f.read()).hexdigest())
        if key in seen:
            os.remove(path)
            os.link(seen[key], path)
        else:
            seen[key] = path
PY
RUN find /runtime/code -name "__pycache__" -prune -exec rm -rf {} + \
 && cd / && tar --sort=name --owner=0 --group=0 --numeric-owner --mtime='2026-01-01 00:00Z' -cf - runtime \
    | zstd -19 -T0 --long=27 -q -o /runtime.tar.zst \
 && ls -la /runtime.tar.zst && du -sh /runtime /runtime/*

FROM scratch
COPY --from=assemble /runtime.tar.zst /
