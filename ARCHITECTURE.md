# TPCloud architecture

How the whole thing is put together: the server that installs from one file, the services inside it, the apps and the `tpcloud` command that talk to it, how releases are built and how every machine updates. The [README](README.md) says what TPCloud is and how to run it; this file explains how it works and why it's built this way.

## Contents

1. [The words](#1-the-words)
2. [The big picture](#2-the-big-picture)
3. [The host: one file that is a whole server](#3-the-host-one-file-that-is-a-whole-server)
4. [Requests: the gateway, sign-in and sessions](#4-requests-the-gateway-sign-in-and-sessions)
5. [The services](#5-the-services)
6. [Being reachable: addresses, certificates, discovery](#6-being-reachable-addresses-certificates-discovery)
7. [Setting up a host](#7-setting-up-a-host)
8. [Disks, backups and safety](#8-disks-backups-and-safety)
9. [Clients](#9-clients)
10. [Synced folders and folders on demand](#10-synced-folders-and-folders-on-demand)
11. [Releases and updates](#11-releases-and-updates)
12. [Docker mode](#12-docker-mode)
13. [Rules the code follows](#13-rules-the-code-follows)

---

## 1. The words

| Word | Meaning |
|---|---|
| **Network** | One host, its accounts and its addresses. It has a permanent id (a UUID made once) and a name. |
| **Host** | The Linux machine running `tpcloud serve`: a Raspberry Pi, a PC, a VM. One per network. |
| **Client** | Anything signed in to a network: the iPhone/Mac app, the Linux app, the `tpcloud` command on any computer, or a browser. A computer can be signed in to several networks. |
| **Module** | An optional part of the host: **Store** (files, photos, share links) and **Home** (the house: blinds, switches). Auth and the gateway always run. |
| **Runtime** | Everything the host runs besides the Rust program itself (Python, the services' code, the web apps, Caddy, Mosquitto…), packed inside the binary. |

## 2. The big picture

```
           ┌──────────────────────── clients ────────────────────────┐
           │ iPhone / Mac app   Linux app   tpcloud command   browser │
           └───────┬───────────────┬─────────────┬──────────────┬─────┘
                   │  https, the same paths, Authorization: Bearer │ (browsers: cookie)
     ┌─────────────┼───────────────┼─────────────┼──────────────┼───────────────┐
     │  your domain (Cloudflare Tunnel)   ·   *.ts.net (Tailscale)   ·   tpcloud.local │
     └─────────────────────────────────────┬──────────────────────────────────────┘
                                           │
 ┌─────────────────────── the host: systemd tpcloud.service = `tpcloud serve` ───────────────────────┐
 │                                                                                                    │
 │  cloudflared ─▶ gateway (Caddy) ──forward_auth──▶ auth :8401  (accounts, sessions, network card)   │
 │                   │  /login /accounts / /photos /share /home …   (built web apps, served by Caddy)  │
 │                   ├─ /store/api, /share/api ──▶ store-api :8402 ──▶ files folder or Btrfs pool     │
 │                   └─ /home/api ───────────────▶ home-api  :8403 ──▶ mqtt-broker :1883 ◀── switches  │
 │                 OTA listener (/firmware only) ◀───────────────────────────────────────── switches  │
 │                                                                                                    │
 │  supervisor: starts/restarts each process · nightly backup · daily update check · admin requests   │
 └────────────────────────────────────────────────────────────────────────────────────────────────────┘

 tpcloud.migueltaibo.com (Cloudflare Worker, site/) ── /install · /get · /download/… ──▶ GitHub releases
```

What lives where in the repo:

| Path | What | Language |
|---|---|---|
| `cli/` | The `tpcloud` program: the host (installer, supervisor, setup, backups, updates, terminal app) and the client (sign-in, sync, terminal app). One crate, two builds | Rust |
| `cli/runtime/Dockerfile` | Builds the runtime archive the host binary carries | Docker |
| `services/auth/` | Accounts, passkeys, password + TOTP, QR sign-in, sessions, admin, the network card | Python, FastAPI |
| `services/store/` | Files, photo library, albums, share links, thumbnails and video posters | Python, FastAPI |
| `services/gateway/Caddyfile` | Every route, for both the binary and Docker | Caddy |
| `web/` | The web apps (`login`, `accounts`, `cloud`, `store`, `photos`, `share`, `home`, `setup`) on one design system (`web/ui`) | Vue 3 |
| `desktop/` | The Linux app | Rust, iced |
| `apple/` | The iPhone, iPad and Mac app, with a File Provider (TPCloud in Files and the Finder) | Swift, SwiftUI |
| `site/` | The download site and the `/install` and `/get` scripts | static + POSIX sh |
| `.github/workflows/release.yml` | Builds every file and publishes a release | GitHub Actions |
| [tphome](https://github.com/mtaibo/tphome) (other repo) | The house's firmware and API; the API is bundled into the host at release time | C++, Python |

## 3. The host: one file that is a whole server

### Why one file

The goal is that anyone can turn a Linux machine into their own cloud with one command and nothing else installed: no Docker, no Python, no packages, no compiler. So the host is **one static Linux binary** (~70 MB) that carries everything it runs and installs itself.

### What's inside the binary

```
tpcloud-linux-<arch>   (static musl binary)
├── the Rust program            ~2.5 MB: installer, supervisor, setup, backups, updates, TUI, client
└── runtime.tar.zst             ~65 MB, zstd -19, included with include_bytes!
    ├── python/                 a portable CPython 3.12 (python-build-standalone)
    ├── py/{auth,store,home}/   each service's pinned packages (binary wheels only)
    ├── code/{auth,store,home}/ each service's code (home = tphome's API)
    ├── web/<app>/              the built web apps
    ├── bin/                    caddy, cloudflared, mosquitto, ffmpeg, ffprobe, rsync,
    │                           btrfs, mkfs.btrfs, cryptsetup, smartctl (all static)
    └── Caddyfile
```

Every third-party program is a static build made for it (mosquitto, rsync, ffmpeg with only libx264 and zimg, the disk tools) or a downloaded static release (Caddy, cloudflared), each download checked against a SHA-256 written in the Dockerfile.

### How it's built

```
cli/build-runtime.sh ── docker build of cli/runtime/Dockerfile ──▶ cli/dist/runtime-<arch>.tar.zst
   context: the files git tracks in services/ and web/, and tphome's api/
      stages: mosquitto · rsync · btrfs · cryptsetup · smartctl · ffmpeg   (third-party, static)
              web     (node:20-alpine, npm ci + build of every app)
              python  (python-build-standalone + pip install --target per service)
              assemble (strip, drop unused stdlib, hard-link duplicates, pack)
cli/build.sh ── cargo build --release --locked in rust:1.88-alpine ──▶ cli/dist/tpcloud-linux-<arch>
   (the runtime archive is copied to cli/runtime.tar.zst and included in the binary)
```

The build context is **only files git tracks**, so a new file that was never `git add`ed is left out of the build (`cli/release.sh` refuses to release while there are any).

`cargo` features: `host` (default) builds the server with the runtime. `--no-default-features` builds only the client (~2 MB), which is the `tpcloud` command for Macs and Linux computers that aren't hosts. Everything host-only sits behind `#[cfg(feature = "host")]`.

### Installing

`curl -fsSL https://tpcloud.migueltaibo.com/install | sh` picks the architecture, downloads the binary and runs `sudo tpcloud install`, which:

1. asks GitHub for the latest release and, if it's newer than this file, downloads and runs that one instead;
2. copies itself to `/usr/local/bin/tpcloud` (copy + rename, so a running binary is never half-written);
3. unpacks the runtime beside `/opt/tpcloud/runtime` and swaps it in;
4. creates the `tpcloud` system user and group, and `/var/lib/tpcloud` with its permissions;
5. runs the setup (in the terminal, or from another device: see [§7](#7-setting-up-a-host));
6. writes and enables `tpcloud.service`, and starts it.

On NixOS, where `/etc/systemd/system` is read-only, it stops before installing anything and prints the `configuration.nix` snippet to declare the service instead.

### What's on disk

| Path | What |
|---|---|
| `/usr/local/bin/tpcloud` (+ `tphome` link when Home is on) | The program |
| `/opt/tpcloud/runtime/`, `/opt/tpcloud/VERSION` | The unpacked runtime, replaced whole on every update |
| `/var/lib/tpcloud/tpcloud.env` | Settings (640 root:tpcloud, holds the tunnel token) |
| `/var/lib/tpcloud/data/auth/` | Accounts, sessions, passkeys, sign-in history (SQLite) |
| `/var/lib/tpcloud/data/store/` | Photo index, albums, share links, upload state (SQLite) and the thumbnail and video caches |
| `/var/lib/tpcloud/home/` | The house: its settings, database, firmware files, the broker's data |
| `/var/lib/tpcloud/caddy/` | Caddy's data: certificates, the local CA |
| `/var/lib/tpcloud/run/` | Live state: `status.json`, `update.json`, `latest.json`, `backup.json`, the local CA's copy, generated Caddy sites and cloudflared config, locks, downloads |
| `/var/lib/tpcloud/requests/` | Where auth drops an admin's `check`/`update` request for the supervisor (0770 root:tpcloud) |
| `/var/lib/tpcloud/logs/` | One log per process, rotated at 10 MB |
| `/var/lib/tpcloud/keys/` | The encrypted pool's key (0400) |
| `EXTERNAL_DISK_PATH` | People's files: a folder (default `/var/lib/tpcloud/files`) or the Btrfs pool at `/mnt/tpcloud`. Never touched by install, update or backup |

Every path is overridable with `TPCLOUD_APP_DIR`, `TPCLOUD_STATE_DIR`, `TPCLOUD_BIN_DIR`, `TPCLOUD_SYSTEMD_UNIT` (for tests). All OS-specific code (systemd, users and groups, FHS paths, disks) lives in `cli/src/platform/linux/`, behind functions a macOS or Windows host could implement later; nothing outside it calls `systemctl` or `useradd`.

### The supervisor (`tpcloud serve`)

systemd runs one service, `tpcloud.service` (`Restart=always`, `KillMode=mixed`, hardened with `NoNewPrivileges`, `ProtectKernel*`, `PrivateTmp`…). Its `ExecStart` is `tpcloud serve`, the supervisor (`cli/src/supervisor.rs`), which starts what the settings ask for (`services.rs` `plan()`):

| Process | Program | Listens on | Runs as | When |
|---|---|---|---|---|
| `auth` | uvicorn (auth) | `127.0.0.1:8401` | `tpcloud` | always |
| `store-api` | uvicorn (store) | `127.0.0.1:8402` | root (writes the files disk, runs the mirror) | Store on |
| `home-api` | uvicorn (tphome's API) | `127.0.0.1:8403` | `tpcloud` | Home on |
| `mqtt-broker` | mosquitto | `0.0.0.0:1883` (the switches) | `nobody` | Home on |
| `gateway` | caddy | the site (see [§6](#6-being-reachable-addresses-certificates-discovery)); OTA `/firmware` | root (binds 80/443) | always |
| `cloudflared` | cloudflared | — | `tpcloud` | a tunnel is set up |

- Each process gets **only the environment it needs** (settings can't pass `LD_*`, `PYTHON*`, `PATH`) and its own process group, so stopping it also stops its children (ffmpeg, rsync).
- A process that dies is restarted after 1 s, doubling to 30 s while it keeps dying; one that ran over a minute restarts at once. Logs go to `logs/<name>.log`; `run/status.json` (pid, uptime, restarts, last exit) is written every 5 s.
- On SIGTERM it stops them in reverse order (tunnel and gateway first), 10 s each, then SIGKILL.
- Every 5 s it looks in `requests/` for an admin's update or check (see [§11](#11-releases-and-updates)) and copies Caddy's local CA to `run/` for auth.
- Every 10 min (the first one 10 min after start, so a crash loop can't trigger it) it makes the nightly backup when due and, once a day, asks GitHub for the newest release (`run/latest.json`).

### Settings

`/var/lib/tpcloud/tpcloud.env` is a plain `KEY=value` file, edited one key at a time with comments kept (`envfile.rs`). It stays compatible with the Docker mode's `.env`, which is why some keys keep Docker names (`COMPOSE_PROFILES`). The main ones:

| Key | Meaning |
|---|---|
| `TPCLOUD_URL` | The main public address (WebAuthn origin, share links) |
| `TPCLOUD_NETWORK_ID`, `TPCLOUD_NETWORK_NAME` | The network's permanent id and its name |
| `TPCLOUD_LOCAL`, `TPCLOUD_LOCAL_HOST`, `TPCLOUD_LOCAL_NAMES`, `TPCLOUD_TAILSCALE`, `TPCLOUD_TUNNEL_*`, `TUNNEL_TOKEN` | The other addresses ([§6](#6-being-reachable-addresses-certificates-discovery)) |
| `TPCLOUD_SITE`, `TPCLOUD_TLS`, `TPCLOUD_HTTP_PUBLISH`, `TPCLOUD_OTA_PUBLISH` | How the gateway listens |
| `TPCLOUD_MODULES` | `store`, `home` |
| `EXTERNAL_DISK_PATH`, `TPCLOUD_POOL*` | Where the files are, and the pool if the setup made one |
| `TPCLOUD_BACKUP_DIR`, `TPCLOUD_BACKUP_KEEP` | Nightly backups of TPCloud's own data |
| `TPCLOUD_SETUP` | `pending` = serve the setup page instead of TPCloud |

## 4. Requests: the gateway, sign-in and sessions

### Routing

One Caddyfile (`services/gateway/Caddyfile`) holds every route in a `(tpcloud)` snippet, imported by every site the host answers on (the main address, the local names, Tailscale's name). Each module is a path, not a subdomain:

| Path | Goes to | Signed in |
|---|---|---|
| `/login`, `/accounts`, `/` | sign-in page, account settings, dashboard (static) | `/accounts` and `/` yes |
| `/auth/*` | auth | — (auth checks itself) |
| `/store`, `/store/api/*` | Files web app, store-api | yes |
| `/photos` | Gallery web app (data from `/store/api`) | yes |
| `/share`, `/share/api/share*`, `/share/api/open/*` | public share links, only those store-api endpoints | no |
| `/home`, `/home/api/*` (+ WebSocket) | Home's panel, home-api | yes |
| `/.well-known/tpcloud` | the network card (auth) | no |
| anything else | the dashboard's catch-all (sends to sign-in) | — |

A protected route runs `forward_auth` to auth's `/auth/passkey/validate` **before** stripping the prefix, so the backends still see the `/api/...` paths they always had. Exceptions: thumbnails, posters and previews skip `forward_auth` (store-api checks the session itself, so a gallery of hundreds of thumbnails doesn't pay two round trips each). Web apps are served by Caddy itself: `/assets/*` cached for a year, everything else `no-store`. Security headers on everything (HSTS, nosniff, COOP, Referrer-Policy, Permissions-Policy). The client's IP comes from `CF-Connecting-IP`/`X-Forwarded-For` of trusted private proxies, passed to auth as `X-Real-IP`.

A second listener (the OTA site) answers only `/firmware`, so the house's switches can download updates without a session; it's never reachable through the tunnel.

### Sessions: one session, two ways to carry it

- **Browsers** get a host-only cookie, `__Host-tpcloud_session` (Secure, HttpOnly). Host-only means it belongs to exactly one address.
- **Native clients** (apps, the command) send `Authorization: Bearer <token>`. They get the token in the `X-TP-Session` header of their sign-in and say who they are with `X-TP-Client` (`ios`, `macos`, `linux`, `cli`). A bearer token works on **every address of the network**, so a client can switch from `tpcloud.local` at home to the public address outside without signing in again.

Auth reads either (`security.session_token`), and store-api and home-api pass both on when they check a session. Sessions slide (renewed as they're used): web 30 days with «Keep me signed in», 12 h without; native 90 days. Expired sessions are deleted hourly; the sign-in history (`login_events`) is kept 180 days.

### Signing in

| Way | Who | How |
|---|---|---|
| Passkey | browsers | WebAuthn, discoverable credentials, `RP_ID` = the main address's domain |
| Password + TOTP | everyone | bcrypt; a session waiting for its TOTP code lasts 10 min |
| QR / approve elsewhere | browsers, the command | the new device shows a QR or a link (`/accounts/approve/<id>`); a signed-in device approves it; the new device's poll gets the session |

Limits are in memory (wrong passwords per account and per IP, wrong TOTP codes per user), no answer reveals whether an account exists, TOTP codes are single-use, a password change ends every other session, and there's no `/docs` or OpenAPI.

### The network card

`GET /.well-known/tpcloud` (= auth's `/auth/network`) is public and describes the network: `{id, name, version, addresses: [{url, kind: local|tailscale|public}], modules, ca_sha256}`. It's what every client reads when it adds a network ([§9](#9-clients)).

## 5. The services

### Auth (`services/auth`)

FastAPI + SQLModel on SQLite. Routes: passkeys (`passkey.py`, including `/validate` for the gateway and `/me`), password and TOTP, QR sign-in, account (profile, sessions, activity, language), admin (users, all sessions, the host's version and updates), sign-in flow redirects, and the network card. Small scripts (`bootstrap.py`, `manage.py`) let the `tpcloud` program create the owner and manage users locally, run with the bundled Python on the same database.

### Store (`services/store`)

FastAPI + SQLModel, Pillow (+ HEIF), ffmpeg/ffprobe for videos, rsync for the admin's mirror.

- **Files** live as plain files on the disk, in areas checked by `utils.check_access`: `users/<email>/` (each person's own), `shared/` (everyone's), `photos/<email>/YYYY/MM/` (the photo library). No database holds the files themselves: what's on disk is the truth, so the disk can be read, copied or backed up by any tool.
- **The photo library** is indexed in `shares.db` (date, size, dimensions, checksum, source) for fast grids, with albums and favourites. The iPhone app backs up photos and videos in 2 MB chunks that survive interruptions (`upload-chunk`, resumable, with the original date).
- **Thumbnails, previews, posters** are made on demand and cached under `data/store/{thumbs,media}` by a hash of `path|mtime|kind`, where the path is written in a fixed form whatever the real disk is, so moving the data never invalidates the cache.
- **Share links** (`shares.py`, `share_access.py`): a token for a file or folder, with an optional password (rate-limited), optionally editable (visitors upload, create folders, rename), optionally listed as public; folders download as a streamed ZIP.
- **Folder APIs for computers**: `/api/files/tree` (the whole tree with sizes and dates, used by synced folders) and uploads that keep the file's date.

### Home (tphome's API)

The house's API lives in the [tphome](https://github.com/mtaibo/tphome) repo; each release bundles tphome's `main` into the runtime. It talks MQTT to the switches through the bundled Mosquitto, keeps devices and firmware in its own SQLite database, checks sessions against auth (and admin rights for locks), and pushes live state over a WebSocket. The `tphome` command (a link to `tpcloud`) drives it from a terminal: locally on the host, or over the network when signed in.

### The web apps (`web/`)

Vue 3 apps built with Vite, all importing the shared design system `web/ui` (iOS-style components, light and dark, English/Spanish per account through `i18n.js` pairs). They're plain static files served by the gateway and talk to the same APIs as the native apps. `web/setup` is the page a host serves while it isn't set up yet.

## 6. Being reachable: addresses, certificates, discovery

A network can have **several addresses at once**, and clients pick the fastest one that answers:

| Address | How | Certificate |
|---|---|---|
| `tpcloud.local` (or another `.local` / router name) | the host answers on 443 on the local network; announced over mDNS | the host's own CA (Caddy `tls internal`), pinned by the apps |
| `<machine>.<tailnet>.ts.net` | Tailscale; Caddy takes the certificate from tailscaled | public (Tailscale's) |
| your own domain | a Cloudflare Tunnel: either a token (tunnel managed in Cloudflare's dashboard) or one the setup creates with `cloudflared tunnel login` (locally managed ingress); or port 443 open | Cloudflare's |

- The gateway's main site is plain HTTP on `127.0.0.1:8080` when something in front terminates TLS (the tunnel), or HTTPS on 80/443 itself. Extra sites (local names, Tailscale) are generated into `run/caddy-sites/` before each start (`network::extra_sites`), all importing the same routes.
- **The local CA:** no public CA signs `.local` names, so the host signs them with its own root. Apps never show a warning: when they add a network they download `/auth/network/ca.crt`, check its SHA-256 against the card's `ca_sha256`, and from then on trust that root only for that network's local addresses (trust on first use, then pinned). Browsers show the warning once.
- **Discovery:** the host announces `_tpcloud._tcp` (port 443, TXT `id`, `v`, `path=/.well-known/tpcloud`) and the name `tpcloud.local` with a responder built into the binary (`mdns-sd`), so it needs no avahi. A host waiting to be set up announces `_tpcloud-setup._tcp` instead. The static musl client has no NSS, so it resolves `*.local` itself over mDNS.

## 7. Setting up a host

One setup engine (`cli/src/engine.rs`: answers → checks → apply) with three front ends, so the steps and checks exist once:

```
                      ┌─ terminal (setup.rs)         sudo tpcloud setup
  engine.rs ──────────┼─ setup page (web/setup)       http://<host>.local  (served by setup_server.rs)
  answers · check()   └─ the apps                    «Set Up a New Host» (iPhone/Mac), Linux app
  · apply()               (setup API over HTTP: claim → facts → check → apply → progress)
```

Steps: network name → files (a folder, or disks to format as a pool) → backups → modules → at home (local names) → from outside (Tailscale, Cloudflare, open port) → the owner's account. Nothing is applied until the end; disks to erase are named and must be confirmed.

A fresh host with no terminal runs in **setup mode** (`TPCLOUD_SETUP=pending`): the supervisor serves the setup page and API on the local network only, protected by a **6-digit pairing code** (printed by the install, `sudo tpcloud status` and the journal; 10 wrong codes lock it for 5 min). With no screen and no SSH, the first device on the local network in the first 15 minutes may claim it. When the apply ends, the setup server exits and systemd starts TPCloud.

## 8. Disks, backups and safety

### Files: a folder or a pool

- **A folder** on any mounted filesystem, used as it is.
- **A Btrfs pool** the setup formats: single, RAID1 or RAID10 (no RAID5/6), optionally encrypted with LUKS2 (key in `keys/pool.key`, a recovery key shown once), mounted at `/mnt/tpcloud` with zstd compression. At boot `mnt-tpcloud.mount` (after `tpcloud-storage-unlock.service`) mounts it, but a missing disk never blocks the boot; `tpcloud.service` has `RequiresMountsFor=` the files folder, so with the disk missing TPCloud stays stopped instead of filling the system disk. Monthly scrub, device stats and SMART in `tpcloud status`; `tpcloud storage add <disk>` grows it.

### Backups of TPCloud's own data

`backup.rs`: every night between 03:00 and 06:00 (or when the last good one is over 48 h old), the whole state folder except logs, run files and regenerable caches goes into `TPCLOUD_BACKUP_DIR/<date_time>/`, built as `.partial` and renamed, 14 kept. SQLite databases (recognised by their header, not their name) are copied with SQLite's online backup API and checked with `quick_check`, so the copy is consistent while everything runs. People's files aren't included: they live on their own disk, mirrored by the admin's rsync or the pool's RAID. `sudo tpcloud restore <copy>` makes a backup of the current state first, then puts the copy back.

### Who can read what

The `tpcloud` user (no shell) runs auth, home-api and cloudflared; store-api and Caddy still run as root (Store writes the files disk; Caddy binds 80/443). The state folder is 751 root:tpcloud, settings 640, each service's data readable only by it, logs and run files by the group (so `tpcloud status` and `tpcloud logs` work without sudo for users in the group).

## 9. Clients

### What every client does the same way

```
add a network:  found on the LAN (_tpcloud._tcp) · typed address · (QR later)
      │
      ▼
GET /.well-known/tpcloud ──▶ id, name, addresses, ca_sha256
      │   not a public certificate? GET /auth/network/ca.crt, its SHA-256 must equal ca_sha256 → pinned
      ▼
sign in (password + TOTP, or approve in a browser) ──▶ token from X-TP-Session, kept per network
      │
      ▼
every request: probe all addresses at once, use the first that answers (local > Tailscale > public),
               Authorization: Bearer <token>, X-TP-Client: <platform>
```

The saved networks are per computer: `~/.config/tpcloud/networks.json` on Linux (shared by the command and the Linux app, 0600), `~/Library/Application Support/tpcloud/` for the command on a Mac, UserDefaults + Keychain in the Apple app.

### The `tpcloud` command (client build)

The same Rust crate without the `host` feature: ~2 MB, static on Linux, universal on Mac. `tpcloud login`, `networks`, `whoami`, admins' `users`/`sessions`/`host`, `tphome`, `sync`, `update`, `delete`; `tpcloud` alone opens a terminal app (`client/tui.rs`: Overview, Files, Sync, Shares, Home, Accounts, Sessions, Server) whose worker thread does every network call, so keys never wait. On a host, the server build has every client command too: `tpcloud` decides by whether `/var/lib/tpcloud/tpcloud.env` exists.

### The Linux app (`desktop/`)

Rust with iced 0.13 (Wayland-native, GPU), reqwest + rustls with the same pinned-CA verifier, built for glibc (Wayland, X11 and GL are loaded at run time). Files (Finder-like, list and icons), Photos (the whole library from one `/store/api/photos/index` request, only the rows on screen built, thumbnails fetched in bulk and decoded off the UI thread), Blinds, Account, Server, Settings. Cache-first: the last listing, `me`, photos and thumbnails are on disk, so it opens instantly and refreshes underneath.

### The Apple app (`apple/`)

A SwiftPM package (`TPCore`, `TPUI` and one feature target per section) plus an XcodeGen project for the iPhone/iPad and Mac apps, a widget and a **File Provider** extension (`App/FileProvider/`): TPCloud as a location in the Finder and in the iPhone's Files app, files fetched when opened. `TPConnection` holds the network in use (address, token, pinned CA) and `NetworkStore` the saved networks; photo backup runs in the background in resumable chunks.

### Browsers

Use the web apps on any of the network's addresses with the cookie session; nothing to install.

## 10. Synced folders and folders on demand

`tpcloud sync add ~/store` on a computer keeps a folder tied to a folder in the cloud. Two kinds:

| Kind | Where | How |
|---|---|---|
| **On demand** (default on Linux) | Linux with FUSE | The folder is a FUSE mount showing every file in the cloud; a file is downloaded when opened, kept 24 h (or for good with `tpcloud sync keep`), and what's written goes up |
| **Full copy** (`--full`, and Macs) | anywhere | A real two-way sync: every file on both sides, conflicts kept as «name (conflict …)» copies |

On a Mac, files on demand are the Apple app's File Provider instead.

### The pieces

```
tpcloud sync add / keep / free / mode / pause / resume      (the command, or the terminal app)
        │ writes ~/.config/tpcloud/sync.json (the folders) and restarts the service
        ▼
tpcloud-sync.service   (systemd user unit; launchd agent on a Mac)  =  tpcloud sync run
        ├── full copies: a pass when something changed here (checked every 3 s) or every 30 s there
        └── folders on demand: one FUSE mount each (fuser, through the system's fusermount3)
               ├── names, sizes, dates   ← store /api/files/tree, every 30 s, kept in ~/.cache/tpcloud/<id>/tree.json
               ├── opened files          → ~/.cache/tpcloud/<id>/files/<path>  (index.json: when each was last opened)
               ├── written files         → uploaded on close, listed in pending.json until the server has them
               └── mkdir/rm/rename       → the store API at once
```

`tpcloud sync` and the terminal app show each folder's state from `sync/status.json` (written by the service) **and from the system's mount table**, so a folder that isn't mounted says so («not mounted, the folder looks empty») instead of showing as synced.

### Keeping it alive

- The unit is `Restart=always` with `RestartPreventExitStatus=3`: whatever ends the service, it comes back, unless it exits 3 itself because no folder is left to keep. (A clean exit 0 under a huge copy once left the folder unmounted for good with `Restart=on-failure`.)
- **FUSE's helper is found by its full path**, not through `PATH`. A systemd user service starts at boot before the desktop session hands it its environment, and on NixOS `fusermount3` lives in `/run/wrappers/bin`, which wasn't on that early `PATH`. The folder then never mounted after a restart and looked empty. The service now points fuser at the helper itself (`FUSERMOUNT_PATH`), and the unit also sets a `PATH` with the wrappers. A unit written by an older version is rewritten by the service at its next start, and `tpcloud update` restarts a running service so the new program takes over.
- **Nothing written is lost to a crash**: a file goes into `pending.json` *before* its upload starts, so if the service dies mid-upload the next start sends it again. Until the server has it, a pending file keeps showing in the folder, is never evicted by the 24 h cleanup, and is never replaced by the server's older copy.
- On SIGTERM the service drops its FUSE sessions (unmounting); a mount left by a crash («Transport endpoint is not connected») is lazily unmounted at the next start.
- Turning a folder back into a full copy, or removing it, moves every cached and pending file back into the folder first.

## 11. Releases and updates

### What a release contains

| File | For | Built by |
|---|---|---|
| `tpcloud-linux-amd64`, `tpcloud-linux-arm64` | hosts (server + client) | `build` job: `cli/build.sh` with the runtime |
| `tpcloud-cli-linux-amd64`, `tpcloud-cli-linux-arm64` | Linux computers | `client-linux` job: `cli/build-client.sh` |
| `tpcloud-cli-macos` | Macs (Apple silicon + Intel) | `client-macos` job: cargo on macOS + `lipo` |
| `tpcloud-app-linux-amd64`, `tpcloud-app-linux-arm64` | the Linux app | `desktop` job: `desktop/build.sh` |

Each job runs on a native runner of its architecture (GitHub's arm64 Linux runners for arm64). GitHub stores a SHA-256 for every file, and every update checks it before replacing anything.

### Making a release

```
cli/release.sh [patch|minor|X.Y.Z]
   │ checks: on main, clean, not behind origin · no untracked files the build would miss
   │         · every npm lockfile has both musl builds of its native packages · version not released
   │ bumps cli/Cargo.toml + cli/Cargo.lock together, commits «chore: release tpcloud X.Y.Z», pushes
   ▼
gh workflow run release.yml -f version=X.Y.Z
   │
   ├─ version        (seconds) the asked version = Cargo.toml = Cargo.lock, and not released yet
   ├─ build ×2       runtime + host binary (third-party stages from the Actions cache)
   ├─ desktop ×2     the Linux app
   ├─ client-linux ×2
   ├─ client-macos   (may wait for a runner; never holds the release back)
   │
   ├─ release        when the Linux jobs succeed: creates the release AND the tag vX.Y.Z on the built
   │                 commit, uploads the files (the previous Mac command as a placeholder if needed)
   └─ mac            when the Mac build ends: replaces the Mac command
```

Why it's built this way:

- **The tag exists only if the release does.** The tag used to be pushed first and the build came after; a failed build left a tag that couldn't be moved, so every failure cost a new patch number (0.5.1, 0.5.4, 0.5.6 and 0.5.7 were tags with no release). Now the workflow creates the tag when it publishes, so after a failure you fix, commit and run `cli/release.sh X.Y.Z` again with the same version. `cli/release.sh --retry` reruns only the failed jobs (a busy upstream server, a runner that never came).
- **Mistakes are caught in seconds, not after ten minutes**: a version only half-bumped (the build is `--locked`), files left out of git, lockfiles missing the Linux packages `npm ci` needs.
- **The Mac never holds a release back**: GitHub's macOS runners sometimes take ten minutes or never come.
- **The runtime's third-party stages are cached** (`docker buildx` with the GitHub Actions cache): a release rebuilds only the web apps and the code, and doesn't download from VideoLAN or samba.org again, whose outages broke two releases.
- Pushing a `v*` tag by hand still works the old way.

The download site (`site/`, a Cloudflare Worker deployed on every push to `main` that touches it) never needs a change for a release: `/download/...` redirects to `releases/latest/download/<file>`.

### Updating

| Machine | Command | What happens |
|---|---|---|
| A host | `tpcloud update` (asks for the password itself) | latest release from GitHub → download to `run/` with size and SHA-256 checked → the new file runs `install`: swaps the runtime and binary, restarts the service (a few seconds down) |
| A host, from an app | Server screen (web, iPhone/Mac, Linux app, client terminal app) or `tpcloud host update` | auth drops `requests/update`; the supervisor runs `tpcloud update` as a separate transient unit (`systemd-run`), so the service's own restart can't kill it; progress in `run/update.json`, shown by the apps |
| A Mac or Linux computer | `tpcloud update` | downloads the command (and the Linux app if installed), checks both, replaces them (sudo once if needed), restarts the sync service; then, if you're an admin of a host on an older version, offers to update it too (Enter = yes) |

`tpcloud host update` doesn't trust the host's last daily check (a release from this morning looked like «the latest»): it always asks the host to update, the host asks GitHub itself, and the command follows `update.json` until the host runs the new version or says it already had the newest.

## 12. Docker mode

`docker-compose.yml` runs the same services as containers (`gateway` built with every web app inside, `auth`, `store-api`, `cloudflared`), with the same Caddyfile: its defaults are Docker's service names, overridden by `TPCLOUD_*` variables when the binary runs it. It's still supported but no longer how the reference host runs; `sudo tpcloud install --adopt <folder>` moves a Docker install to the binary (settings, databases, caches and the house's data copied with their dates).

## 13. Rules the code follows

- **Nothing to install on a host.** Every program it runs is inside the binary; anything new must be a static build added to `cli/runtime/Dockerfile`, with its SHA-256.
- **The disk is the truth for files.** Databases index and describe; they never hold the only copy of anything.
- **Caches never depend on where things are.** Keys are built from fixed-form paths, mtimes are kept when moving data, so a move or a migration never rebuilds thousands of thumbnails.
- **OS-specific code stays in `platform/`.** Linux is the only host today; macOS and Windows hosts are meant to slot in behind the same functions.
- **Clients pin, never prompt.** A network's local CA is trusted after checking it against its own card; no client ever asks the person to accept a certificate.
- **Long or risky work runs outside what it might restart.** Host updates run as their own unit; the sync service lets go of its mounts before exiting.
- **Every update checks GitHub's checksum and replaces atomically** (download beside, verify, rename), so a failed update leaves the old version running.
- **Pinned dependencies everywhere**: `Cargo.lock` with `=` versions, `package-lock.json` per web app, the services' `requirements.txt`, GitHub Actions by commit SHA.
