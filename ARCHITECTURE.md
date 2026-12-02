# TPCloud architecture

How the whole thing is put together: the server that installs from one file, the services inside it, the apps and the `tpcloud` command that talk to it, how releases are built and how every machine updates. The [README](README.md) says what TPCloud is and how to run it; this file explains how it works and why it's built this way.

## Contents

1. [The words](#1-the-words)
2. [The big picture](#2-the-big-picture)
3. [The host: one file that is a whole server](#3-the-host-one-file-that-is-a-whole-server)
4. [Requests: the gateway, sign-in and sessions](#4-requests-the-gateway-sign-in-and-sessions) (one session per browser across addresses, passkeys)
5. [The services](#5-the-services)
6. [Being reachable: addresses, certificates, discovery](#6-being-reachable-addresses-certificates-discovery)
7. [Setting up a host, and managing it from the web](#7-setting-up-a-host-and-managing-it-from-the-web)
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
     │  your domain (Cloudflare Tunnel)   ·   *.ts.net (Tailscale)   ·     cloud.local │
     └─────────────────────────────────────┬──────────────────────────────────────┘
                                           │
 ┌─────────────────────── the host: systemd tpcloud.service = `tpcloud serve` ───────────────────────┐
 │                                                                                                    │
 │  cloudflared ─▶ gateway (Caddy) ──forward_auth──▶ auth :8401  (accounts, sessions, network card)   │
 │                   │  /login /accounts / /photos /share /home …   (built web apps, served by Caddy)  │
 │                   ├─ /store/api, /share/api ──▶ store-api :8402 ──▶ files folder or Btrfs pool     │
 │                   ├─ /home/api ───────────────▶ home-api  :8403 ──▶ mqtt-broker :1883 ◀── switches  │
 │                   └─ /brain/api, /brain/mcp ──▶ brain-api :8404 ──▶ notes under git (data/brain)    │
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
5. runs the setup (in the terminal, or from another device: see [§7](#7-setting-up-a-host-and-managing-it-from-the-web));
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
| `/var/lib/tpcloud/data/brain/` | Brain: each account's notes under git with its search index (`users/<email>/`), and the grants, tokens, activity and proposals (`brain.db`). 700, the `tpcloud` user's |
| `/var/lib/tpcloud/home/` | The house: its settings, database, firmware files, the broker's data |
| `/var/lib/tpcloud/caddy/` | Caddy's data: certificates, and the local authority (`data/caddy/pki/authorities/local/`: the root TPCloud made, limited to local names, with `tpcloud-constraints`; an older one kept as `old-authority-<time>/` after a renewal) |
| `/var/lib/tpcloud/run/` | Live state: `status.json`, `update.json`, `latest.json`, `backup.json`, `apply.json` (a settings change from the web), `control.sock` (the web's way to manage the host, [§7](#7-setting-up-a-host-and-managing-it-from-the-web)), the local CA's copy, generated Caddy sites and cloudflared config, locks, downloads |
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
| `brain-api` | uvicorn (brain) | `127.0.0.1:8404` | `tpcloud` | Brain on |
| `mqtt-broker` | mosquitto | `0.0.0.0:1883` (the switches) | `nobody` | Home on |
| `gateway` | caddy | the site (see [§6](#6-being-reachable-addresses-certificates-discovery)); OTA `/firmware` | root (binds 80/443) | always |
| `cloudflared` | cloudflared | — | `tpcloud` | a tunnel is set up |

- Each process gets **only the environment it needs** (settings can't pass `LD_*`, `PYTHON*`, `PATH`) and its own process group, so stopping it also stops its children (ffmpeg, rsync).
- A process that dies is restarted after 1 s, doubling to 30 s while it keeps dying; one that ran over a minute restarts at once. Logs go to `logs/<name>.log`; `run/status.json` (pid, uptime, restarts, last exit) is written every 5 s.
- On SIGTERM it stops them in reverse order (tunnel and gateway first), 10 s each, then SIGKILL.
- Every 5 s it looks in `requests/` for an admin's update or check (see [§11](#11-releases-and-updates)) and copies Caddy's local CA to `run/` for auth.
- It answers on `run/control.sock`, through which admins manage the host from the web ([§7](#7-setting-up-a-host-and-managing-it-from-the-web)).
- Before Caddy's first start on a host that answers at home, it makes the local certificate authority, limited to local names ([§6](#6-being-reachable-addresses-certificates-discovery)).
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
| `/brain`, `/brain/api/*`, `/brain/oauth/authorize` | Brain's panel (web/brain), brain-api, the OAuth consent | yes |
| `/brain/mcp`, `/brain/oauth/{token,register,revoke}`, `/brain/.well-known/*` | brain-api's MCP server and the OAuth endpoints apps call from their servers | no: a token (personal or OAuth), checked by brain-api |
| `/.well-known/oauth-protected-resource/brain/mcp`, `/.well-known/oauth-authorization-server/brain` | Brain's OAuth metadata where RFC 9728/8414 clients look for it | no |
| `/.well-known/tpcloud` | the network card (auth) | no |
| `/.well-known/webauthn` | WebAuthn related origins: the network's addresses (auth's `/auth/webauthn`) | no |
| `/sw-local.js` | the home route's service worker ([§6](#6-being-reachable-addresses-certificates-discovery)), with its own CSP | no |
| anything else | the dashboard's catch-all (sends to sign-in) | — |

On the local names, plain `http://` is its own small site (the `(trust)` snippet): the trust page, the network card, the CA as a certificate and as an Apple profile, and `/firmware`. Their `https://` sites also import `(home_route)` ([§6](#6-being-reachable-addresses-certificates-discovery)).

A protected route runs `forward_auth` to auth's `/auth/passkey/validate` **before** stripping the prefix, so the backends still see the `/api/...` paths they always had. Exceptions: thumbnails, posters and previews skip `forward_auth` (store-api checks the session itself, so a gallery of hundreds of thumbnails doesn't pay two round trips each). Web apps are served by Caddy itself: `/assets/*` cached for a year, everything else `no-store`. Security headers on everything (HSTS except on `*.local`, nosniff, COOP, Referrer-Policy, Permissions-Policy, and a strict CSP whose `connect-src` is the page's own address). The client's IP comes from `CF-Connecting-IP`/`X-Forwarded-For` of trusted private proxies, passed to auth as `X-Real-IP`.

A second listener (the OTA site) answers only `/firmware`, so the house's switches can download updates without a session; it's never reachable through the tunnel.

### Sessions: one session, two ways to carry it

- **Browsers** get a host-only cookie, `__Host-tpcloud_session` (Secure, HttpOnly). Host-only means it belongs to exactly one address.
- **Native clients** (apps, the command) send `Authorization: Bearer <token>`. They get the token in the `X-TP-Session` header of their sign-in and say who they are with `X-TP-Client` (`ios`, `macos`, `linux`, `cli`). A bearer token works on **every address of the network**, so a client can switch from `cloud.local` at home to the public address outside without signing in again.

Auth reads either (`security.session_token`), and store-api and home-api pass both on when they check a session. Sessions slide (renewed as they're used): web 30 days with «Keep me signed in», 12 h without; native 90 days. Expired sessions are deleted hourly; the sign-in history (`login_events`) is kept 180 days.

Each session is one **device** to its owner: in Account → Devices it can be given a name («Desk at home») and a kind (laptop, desktop computer, phone, tablet, over the detected one), kept on the session (`name`, `kind`; `PATCH /auth/account/session/{id}`).

### One session per browser, on every address

A browser keeps cookies per name, so `cloud.local` and `cloud.example.com` can't share one. Auth carries **the same session** between them instead (`routes/handoff.py`): the other address's cookie gets the very same token, so it's one row, one entry in Devices, renewed together, and signing out on either ends both. It always travels in top-level visits (which carry that address's own cookie), never in a page's background request:

```
pull   the login page at A, signed out:  POST A/auth/handoff/begin  → nonce (cookie on A)
       → B/auth/handoff/start?to=A&nonce   B signed in: one-time code, 60 s → A/auth/handoff/finish
       → A's cookie = B's session token, on to the page you wanted        B signed out → A/login?handoff=none
push   right after signing in at a local address: → public/auth/handoff/pull?back=<page on A>
       (the public address asks A the same way and goes back to that page)
```

- Addresses named must be the network's own (no open redirect); a code works once, only on its address and only in the browser that started (the nonce), so nobody can sign a browser in as someone else with a link.
- The pages' CSP only lets them talk to their own address, so they never probe another one: the server says what's possible. On a local address, `begin` says whether the browser can open the public address (`home_ip.reaches`: auth asks that address's `/.well-known/tpcloud` itself, over the home's same connection, kept 2 min). Having internet isn't enough: Spanish ISPs block some Cloudflare IPs during football matches, the public name's among them, and a browser sent there would sit on a page that never loads instead of the login. On a public address it names a local one only when the browser **is at home** (its IP is the home's: `home_ip.py` learns the home's public IPv4 and IPv6 /64 from Cloudflare's trace every 10 min) **and** has used the local address before (cookie `tpcloud_local_seen`); then the login page goes to `http://<local>/handoff`, the trust page's route, which checks the device trusts the local CA before fetching the session over https. So a session started at `cloud.local` with no internet reaches the public address once it's back.

### Signing in

| Way | Who | How |
|---|---|---|
| Passkey | browsers | WebAuthn, discoverable credentials, one per person and network (below) |
| Password + TOTP | everyone | bcrypt; a session waiting for its TOTP code lasts 10 min |
| QR / approve elsewhere | browsers, the command | the new device shows a QR or a link (`/accounts/approve/<id>`); a signed-in device approves it; the new device's poll gets the session |

**Passkeys: one per network.** A passkey is bound to one name (its RP ID) by the device itself, and Safari won't take a `.local` host as a related origin, so `cloud.local` and a domain can never share one. TPCloud keeps a single passkey per person and network (`config.rp_id_for` is always `RP_ID`):

- **With a domain**, passkeys are the domain's. At `cloud.local` (`config.passkey_address_for`: an address not under `RP_ID`), «Continue with passkey» goes straight to the main address's login with `?then=<local login>`, signs in there and comes back, picking the session up through the handoff; a note under the buttons says so (only there), and with no internet it says to use email and password. Security there sends «Add a passkey» to the main address. Browsers that take the related origins list (`/.well-known/webauthn` on the RP ID's host, listing every address) could use it in place; the domain's own host must serve that list without redirecting.
- **Without a domain**, the main address is the local name, so passkeys are `cloud.local`'s and work with no internet.

Limits are in memory (wrong passwords per account and per IP, wrong TOTP codes per user), no answer reveals whether an account exists, TOTP codes are single-use, a password change ends every other session, and there's no `/docs` or OpenAPI.

### The network card

`GET /.well-known/tpcloud` (= auth's `/auth/network`) is public and describes the network: `{id, name, version, addresses: [{url, kind: local|tailscale|public}], modules, ca_sha256}`. It's what every client reads when it adds a network ([§9](#9-clients)).

## 5. The services

### Auth (`services/auth`)

FastAPI + SQLModel on SQLite. Routes: passkeys (`passkey.py`, including `/validate` for the gateway and `/me`), password and TOTP, QR sign-in, account (profile, devices with their names and kinds, activity, language), admin (users, all sessions, the host: version, updates, overview, settings, backups, certificate, through the control socket), sign-in flow redirects, the session handoff and the home route's tokens (`handoff.py`), the network card, its CA as a certificate and as an Apple configuration profile (`/auth/network/ca.mobileconfig`), and WebAuthn's related origins (`/auth/webauthn`). Small scripts (`bootstrap.py`, `manage.py`) let the `tpcloud` program create the owner and manage users locally, run with the bundled Python on the same database.

### Store (`services/store`)

FastAPI + SQLModel, Pillow (+ HEIF), ffmpeg/ffprobe for videos, rsync for the admin's mirror.

- **Files** live as plain files on the disk, in areas checked by `utils.check_access`: `users/<email>/` (each person's own), `shared/` (everyone's), `photos/<email>/YYYY/MM/` (the photo library). No database holds the files themselves: what's on disk is the truth, so the disk can be read, copied or backed up by any tool.
- **The photo library** is indexed in `shares.db` (date, size, dimensions, checksum, source) for fast grids, with albums and favourites. The iPhone app backs up photos and videos in 2 MB chunks that survive interruptions (`upload-chunk`, resumable, with the original date).
- **Thumbnails, previews, posters** are made on demand and cached under `data/store/{thumbs,media}` by a hash of `path|mtime|kind`, where the path is written in a fixed form whatever the real disk is, so moving the data never invalidates the cache.
- **Share links** (`shares.py`, `share_access.py`): a token for a file or folder, with an optional password (rate-limited), optionally editable (visitors upload, create folders, rename), optionally listed as public; folders download as a streamed ZIP.
- **Folder APIs for computers**: `/api/files/tree` (the whole tree with sizes and dates, used by synced folders) and uploads that keep the file's date.

### Home (tphome's API)

The house's API lives in the [tphome](https://github.com/mtaibo/tphome) repo; each release bundles tphome's `main` into the runtime. It talks MQTT to the switches through the bundled Mosquitto, keeps devices and firmware in its own SQLite database, checks sessions against auth (and admin rights for locks), and pushes live state over a WebSocket. The `tphome` command (a link to `tpcloud`) drives it from a terminal: locally on the host, or over the network when signed in.

### Brain (`services/brain`)

FastAPI, the official MCP SDK, dulwich (git in pure Python, so the host needs no `git`), PyYAML and SQLite. Runs as the `tpcloud` user on port 8404 with its data in `data/brain/`.

- **The vault**: each account's brain is a folder of Markdown notes (optional YAML header: title, type, tags, sensitivity, summary; the brain keeps id, dates and author) under git, in `data/brain/users/<email>/vault`. Every change is a commit whose author is whoever made it (the owner, or the AI behind a grant), so the history says who wrote what and the owner can undo anything. A new brain starts with `_system/rules.md`, the rules every AI is given. Folders are branches: what an AI is allowed into, what the graph collapses into and, later, what a share link points at.
- **The index** (`index.db`, per account): notes, links (`[[wiki links]]` and relative Markdown links, resolved by path, id, title or file name) and an FTS5 search table, kept in step on every write and rebuilt from the vault at will.
- **Grants** (`brain.db`, shared): what one AI may do. Branches allowed and denied (glob patterns), a ceiling (`normal` or `private`), a write mode (`none`, `append`: captures and saved sessions only, `propose`: changes wait for the owner, `write`), and whether it may touch `_system/`. Tokens (`tpb_…`) are stored hashed; every call is logged; revoking one stops its tokens at once. Notes marked `secret` never reach any AI, whatever the grant: they're absent from search, lists, the graph and links, and the owner's own session isn't accepted on the MCP endpoint, so there's no way around it.
- **MCP** (`/mcp`, Streamable HTTP, stateless, JSON answers): `overview` (the map, the rules and the caller's access), `search`, `read`, `list`, `context` (a whole branch as one text within a token budget), `remember` (to `inbox/`), `save_session` (a session note in its topic, a line in the topic's timeline and the day's journal, and proposals for the owner's profile, in one commit), `write` and `edit` (both refuse a stale version, so nobody overwrites a change they haven't seen), `move` (rename or move a note, id and history kept; write access to both places) and `delete` (an AI with `write` only deletes inbox captures it has sorted; the owner anything; it stays in the history); plus the prompts `save-progress` and `catch-up`. Results are Markdown, short enough for small local models.
- **OAuth 2.1** (`oauth.py`), for apps that sign in instead of taking a token (claude.ai, ChatGPT, Gemini): `401` on `/mcp` carries `resource_metadata`; protected-resource metadata (RFC 9728) names brain-api as the authorization server (RFC 8414 metadata at `/brain/.well-known/oauth-authorization-server` and the RFC path form); clients register dynamically (RFC 7591, public clients only, redirect URIs https, localhost http or a native app's scheme) or are identified by a Client ID Metadata Document (an https `client_id` whose JSON is fetched from a public address, no redirects, 64 KB at most). `/oauth/authorize` (behind the session check) keeps the request and sends the browser to the panel's consent screen (`/brain/connect?r=…`): the owner picks branches, private or not, the write mode and `_system`; approving makes (or, for an app connected before, updates) its grant and redirects with a code (10 min, single use) and `iss`. `/oauth/token`: authorization code with PKCE S256 only and the `resource` checked, access tokens (`tpb_at_…`, 1 h) and refresh tokens (`tpb_rt_…`, 90 days) that rotate on every use; a used refresh token coming back revokes its whole family. `/oauth/revoke` too.
- **Requests for more access**: `request_access(what, reason, value?)` (a branch, private notes, a write mode, `_system`) lands in the panel; the owner allows it for an hour, a day, a week or for good. Timed ones are rows in `elevations`, applied to the grant whenever its token is used, removable from the panel; «for good» changes the grant itself. Writing to `_system/` stays impossible without it. A refused write tells the AI it can ask.
- **Deleted accounts**: every MCP request checks with auth that the grant's owner still exists (`GET /internal/accounts/<email>` on auth: outside `/auth`, so the gateway never forwards it, and refused when it came through a proxy), cached 5 minutes.
- **Sources** (`sources.py`): what the brain reads live besides its notes. **Files**: the owner's Store (home folder and `shared/`), through store-api's normal endpoints as the owner: brain-api sends `X-TPCloud-Internal-Key` (a key the supervisor makes on every start and hands only to store-api and brain-api, never on disk) and `X-TPCloud-Internal-User`; store-api accepts them only from 127.0.0.1 without proxy headers, and the gateway strips both headers from every outside request. PDFs (pypdf) and text files are read as text, cached by path, size and date in `data/brain/cache/files`. **Repos**: bare mirrors in `data/brain/repos/` cloned and fetched with dulwich every 15 minutes (refs set from what the remote has: a fetch from a URL moves none), public over https, private with a read-only GitHub token the owner gives in the panel (kept in `brain.db`, passed as basic auth, never in the mirror's config); browse, read, search and log at any ref. **Each branch's files** (since 0.7.3, `branchfiles.py`): a branch is given Store folders by `store:<folder>` in a note's `sources` (its `_index.md`; the panel's «Dar una carpeta»), and every grant that sees that note finds and reads the files under them, live (a PDF uploaded today is listed today, read as text by the server, no AI involved). Only the owner gives folders: a `store:` an AI writes into `sources` is dropped, so no AI can open files to itself. The owner hides any file or folder from every AI (`hidden_files` in `brain.db`; hidden ones vanish from lists, searches, reads and the `_files.md` tables). What each file is for lives in the branch's `_files.md`, a plain table (`| `path` | purpose |`) that `files_list` shows next to each file; files nobody described say so, and `describe_file` (or the panel) fills them in. Grants' own `files` and `repos` patterns still work on top (empty by default); `request_access` can ask for either. MCP tools: `files_list` (by `branch` or `path`), `files_search` (names and purposes), `files_read` (long files in parts), `describe_file`, `repos`, `repo_read`, `repo_search`, `repo_log`. Notes say what they're about with `sources: [repo:owner/name, store:Folder]`, shown to the AI on `read`.
- **Validity and deadlines**: a note's header can say `status: current | superseded | draft` (with `superseded_by`) and `due: YYYY-MM-DD`. Superseded notes go last in search, out of «recently changed», into a list at the end of `context`, and `read` warns the AI. `upcoming` (MCP) and the panel's first screen list what's due. `context(branch, task=…)` puts the notes about the task first.
- **Share links** (`shares.py`): `/share/b/<token>` (or a short code like `SO-7K2P-QX`, also opened over MCP with `open_share`) returns one branch as Markdown (`text/markdown`, `noindex`), built like `context` but contained (only that branch, never private or secret notes, links out turned into text), live or frozen, with optional expiry and view limit, revocable, 60 opens a minute per address, every view logged.
- **The local copy and the AI tools on a computer**: `/api/export` (every note but secret ones) and `/api/agent-instructions` (the canonical pointer from `_system/conventions.md`) feed the client's `tpcloud brain sync`, `brain mcp` (a stdio MCP server relaying to `/brain/mcp` with the computer's own grant token) and `brain setup-agents`.
- **The API** (`/api`, the owner's session): notes, tree, graph, search, history and undo, grants and their tokens and temporary permissions, sources (GitHub token, repos, discover, refresh, browse), shares, the dashboard (`/api/dashboard`: status, upcoming, each project and subject with its repo's weekly commits, recent changes, AIs, inbox), activity, proposals and requests, the OAuth consent, the brain's status (notes, changes, size, where it's stored, its backups, from `run/backup.json` and the backup folders the supervisor passes in), and importing a git bundle as the start of a new brain (history kept).

### Brain's panel (`web/brain`)

Vue 3 on `web/ui`, purple accent. **Overview** (since 0.6.25): a greeting with one search over notes and files, what's due (countdown and urgency colour), every project and subject with its summary and its repo's commits per week, what changed and who changed it, the connected AIs, inbox and requests, and whether the brain is backed up on one disk or two. **Graph** (since 0.6.25 computed so it's instant and folders glide open; since 0.7.1 a network rather than rings, since 0.7.2 in 3D: positions in x, y, z (the brain's branches on a Fibonacci sphere, each folder's children on a golden-angle cone around the way it points, stable jitter on lengths and angles), projected with perspective every frame by sigma itself (what's behind smaller, fainter, labels hidden; a fixed custom bounding box so turning never rescales), since 0.7.4 a left drag turns it like a trackball (the side facing you follows the mouse, the same speed on both axes, applied smoothly, with a capped throw on release) and a right drag (or shift + left) slides it; sigma never sees the button presses (it would pan on a left drag), so clicks are told apart from drags in the view and the node under the mouse is picked from what's drawn (`getNodeAtPosition`: the map may be turning by itself); since 0.7.5 a right click enters a node: the map starts from it and the rest goes (a folder shows what it holds with the folder as the root, its subfolders opened when it holds up to 80 notes; a note shows the notes it links with, either way), a right click on that root goes up a level, on empty space or with the «‹ Cerebro» button back to the whole brain; sigma never sees the moves of a drag (its hover picking reads pixels back from the GPU on every move: that stall was most of the cost of turning, worse in full screen), and the panels over the map aren't blurred (the blur would be recomputed every frame); a closed folder holding a single note opens that note; a full-screen button; the hover label is a pill in the theme's colours (sigma's is white on white in dark mode); `window.__brainGraph` exists only on the dev server, for tests; a slow spin after 6 s alone (none with reduced motion), halos and a slow breathing, wheel/pinch/buttons/keys zoom, sizes scaled down on narrow screens, names from a note's `label` header or its tidied title; sigma blends premultiplied colours, so translucent colours are premultiplied before they reach it; links between notes hidden until you point at a node or turn them on; generated notes hidden by default; colours read once, not per frame). **You** (profile, what you built month by month, topics, saved sessions, journal), **Sources** (Store, GitHub token, repos with a code browser), **Links** (create with preview, expiry, view limit, frozen or live; copy the code; revoke). Before 0.6.25 the Graph was (sigma.js 3 with curved edges and bordered nodes, graphology, ForceAtlas2 in a web worker so the layout animates and never blocks the page; loaded only there: folders are rings that open into their notes and close back, kept as one graph updated by difference; links between notes bundled between whatever is visible; the brain itself as the hub of every branch; edges coloured by branch; a card with each note's summary on hover; the main branches open at first, `?open=a,b` or `?open=all`; search that opens the way to a note), Notes (tree and full-text search, Markdown rendered and sanitised with DOMPurify, `[[links]]` and relative links followed, editing with the note's version so a change made meanwhile isn't overwritten, history with any version shown and restored), Connections (each AI's branches, ceiling, write mode, `_system`, temporary permissions, activity, disconnect; a new token with the lines for Claude Code, Codex and Gemini CLI), Requests (permissions for an hour/day/good, profile proposals, proposed edits side by side) and the OAuth consent screen.

### The web apps (`web/`)

Vue 3 apps built with Vite, all importing the shared design system `web/ui` (iOS-style components, light and dark, English/Spanish per account through `i18n.js` pairs; every password field is `PasswordInput.vue`, with an eye to show what's typed). They're plain static files served by the gateway and talk to the same APIs as the native apps. `web/setup` is the page a host serves while it isn't set up yet; `web/trust` is what a local name serves over plain http ([§6](#6-being-reachable-addresses-certificates-discovery)).

## 6. Being reachable: addresses, certificates, discovery

A network can have **several addresses at once**, and clients pick the fastest one that answers:

| Address | How | Certificate |
|---|---|---|
| `cloud.local` (the «name at home»: `TPCLOUD_LOCAL_HOST`, `cloud` for new hosts; other `.local` or router names besides) | the host answers on 443 on the local network; announced over mDNS | the host's own authority, limited to local names |
| `<machine>.<tailnet>.ts.net` | Tailscale; Caddy takes the certificate from tailscaled | public (Tailscale's) |
| your own domain | a Cloudflare Tunnel: either a token (tunnel managed in Cloudflare's dashboard) or one the setup creates with `cloudflared tunnel login` (locally managed ingress); or port 443 open | Cloudflare's |

- The gateway's main site is plain HTTP on `127.0.0.1:8080` when something in front terminates TLS (the tunnel), or HTTPS on 80/443 itself. Extra sites (local names over https and over http, Tailscale) are generated into `run/caddy-sites/` before each start (`network::extra_sites`).
- **Renaming the name at home** (from the web, [§7](#7-setting-up-a-host-and-managing-it-from-the-web)) keeps the old one as an alias in `TPCLOUD_LOCAL_NAMES`, announced too, so nothing that saved it breaks.
- **Discovery:** the host announces `_tpcloud._tcp` (port 443, TXT `id`, `v`, `path=/.well-known/tpcloud`) and its name at home with a responder built into the binary (`mdns-sd`), so it needs no avahi; aliases go out as `_tpcloud-alias._tcp` hosts. A host waiting to be set up announces `_tpcloud-setup._tcp` instead. The static musl client has no NSS, so it resolves `*.local` itself over mDNS.

### The certificate at home

No public authority signs `.local` names, so the host signs them with an authority of its own (`cli/src/localca.rs`), which every device must trust once:

- **Limited to local names.** It carries X.509 name constraints: valid only for `.local`, `.lan`, `.home`, `.internal`, `.home.arpa`, `localhost`, the network's names at home when it was made, and private addresses. A device that trusts it can't be fooled about any other website with it. It's written where Caddy keeps its local authority, before Caddy's first start, and Caddy issues the local sites' certificates under it. Hosts set up before it existed had Caddy's own, unlimited; **Server → Certificate at home → Limit it to your network** (`control` op `renew_ca`) replaces it (the old one kept aside, the issued certificates dropped) and restarts. Names at home outside the constraints are refused in the settings.
- **Apps never ask.** When they add a network they download `/auth/network/ca.crt`, check its SHA-256 against the card's `ca_sha256` and trust it only for that network's local addresses. If home stops answering but a public address does, the command and the Linux app read the card again there (`net::relearn`, system-trusted) and take a renewed authority or new local names by themselves.
- **Browsers: the trust page.** A typed `cloud.local` opens plain http, so the gateway serves `web/trust` there instead of redirecting to https (where the browser would warn). It checks whether the device already trusts the authority (a 4-second `no-cors` request to the same name over https) and goes on to https if so; if not, it shows that system's steps: a configuration profile (`/auth/network/ca.mobileconfig`) on iPhone, iPad and Mac (a profile installed by hand isn't trusted for websites until a last switch: Certificate Trust Settings on iOS, the certificate's SSL setting in Keychain Access on a Mac; only device management sets that), the certificate and where to import it on Android, Windows and in Firefox or Chrome on Linux, and checks again every 3 seconds. `*.local` gets no HSTS, so a device can always come back to this page after a renewal.

### The home route

On the public address at home, the heavy reads of Files and Photos come straight from the local address, same paths and answers, without leaving the house:

```
page (Files, Photos) ── POST /auth/handoff/local-route ──▶ {local, token}   (only when the browser's IP is the home's)
     │ postMessage
     ▼
/sw-local.js (service worker)  GET /store/api/files/{list,search,tree,thumbnail,poster,preview,view,download,…}, photos/*, albums
     ── https://cloud.local/<same path>?ht=<token> ──▶ local site: (home_route) turns ht into Authorization: Bearer,
     ◀── re-wrapped as this address's own answer        CORS for the public origin only (TPCLOUD_PUBLIC_ORIGIN)
     no answer in 2.5 s (away, or the device doesn't trust home's certificate) → the tunnel, and again in a minute
```

- The token stands in for the browser's session for an hour (`security.issue_home_token`, in memory; the cookie can't travel to another site and stays unreadable to scripts); the page renews it, and asks again when the worker finds it over.
- Only reads go there; anything that changes something goes through the public address.
- The worker's script has its own CSP (`connect-src 'self' https:`), and it hands answers to the page as same-origin responses: the page's CSP checks where an answer came from, not only where it was asked.
- Chrome and Firefox ask once for permission to reach the local network; Safari doesn't.

## 7. Setting up a host, and managing it from the web

One setup engine (`cli/src/engine.rs`: answers → checks → apply) with three front ends, so the steps and checks exist once:

```
                      ┌─ terminal (setup.rs)         sudo tpcloud setup
  engine.rs ──────────┼─ setup page (web/setup)       http://<host>.local  (served by setup_server.rs)
  answers · check()   └─ the apps                    «Set Up a New Host» (iPhone/Mac), Linux app
  · apply()               (setup API over HTTP: claim → facts → check → apply → progress)
```

Steps: network name → files (a folder, or disks to format as a pool) → backups → modules → at home (local names) → from outside (Tailscale, Cloudflare, open port) → the owner's account. Nothing is applied until the end; disks to erase are named and must be confirmed.

A fresh host with no terminal runs in **setup mode** (`TPCLOUD_SETUP=pending`): the supervisor serves the setup page and API on the local network only, protected by a **6-digit pairing code** (printed by the install, `sudo tpcloud status` and the journal; 10 wrong codes lock it for 5 min). With no screen and no SSH, the first device on the local network in the first 15 minutes may claim it. When the apply ends, the setup server exits and systemd starts TPCloud.

### Managing a running host from the web

Account → Administration → **Server** shows the host at a glance (its addresses and which one you're on, health of every process, space, backups with «Back up now», version and updates, the certificate at home) and **Change addresses and settings**: name, name at home and other local names, Tailscale, domain (Cloudflare or open port), modules and backups folder, then a review of what changes, then the progress, which carries on across the restart and offers the new address if the page's one changed.

Auth runs unprivileged and can't change the host, so it asks the supervisor over a Unix socket (`cli/src/control.rs`, `run/control.sock`, 0660 root:tpcloud, and every connection's peer checked with `SO_PEERCRED`: root or the `tpcloud` user only). One JSON line in, one out: `overview`, `settings` (the setup's answers and facts), `check`, `apply`, `progress`, `backup`, `renew_ca`. `apply` runs the same `engine::check`/`engine::apply` as the setup (where the files are and the owner account are never changed from here), records its progress in `run/apply.json` and restarts the service from a transient unit (`systemd-run`), so the restart can't cut it.

## 8. Disks, backups and safety

### Files: a folder or a pool

- **A folder** on any mounted filesystem, used as it is.
- **A Btrfs pool** the setup formats: single, RAID1 or RAID10 (no RAID5/6), optionally encrypted with LUKS2 (key in `keys/pool.key`, a recovery key shown once), mounted at `/mnt/tpcloud` with zstd compression. At boot `mnt-tpcloud.mount` (after `tpcloud-storage-unlock.service`) mounts it, but a missing disk never blocks the boot; `tpcloud.service` has `RequiresMountsFor=` the files folder, so with the disk missing TPCloud stays stopped instead of filling the system disk. Monthly scrub, device stats and SMART in `tpcloud status`; `tpcloud storage add <disk>` grows it.

### Backups of TPCloud's own data

`backup.rs`: every night between 03:00 and 06:00 (or when the last good one is over 48 h old), the whole state folder except logs, run files and regenerable caches goes into `TPCLOUD_BACKUP_DIR/<date_time>/`, built as `.partial` and renamed, 14 kept. SQLite databases (recognised by their header, not their name) are copied with SQLite's online backup API and checked with `quick_check`, so the copy is consistent while everything runs. People's files aren't included: they live on their own disk, mirrored by the admin's rsync or the pool's RAID. `sudo tpcloud restore <copy>` makes a backup of the current state first, then puts the copy back.

`TPCLOUD_BACKUP_COPY` (`sudo tpcloud backup --copy-to <folder>`) is a second folder, best on another disk: each finished copy is copied whole into it (again as `.partial`, renamed at the end) and pruned to the same 14, so losing the backup disk doesn't lose every copy. If the first folder can't be written, the copy is made straight into the second one. Either half failing marks the backup as failed in `status` and the web, with what happened. Naming both folders `tpcloud-backups` at the root of their disks keeps them out of Store's mirror between those disks, which skips `/tpcloud-backups/` on both sides.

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

Clients keep what they learned at sign-in, and the command and the Linux app refresh it when home doesn't answer but a public address does (a renewed certificate at home, a renamed local name). The saved networks are per computer: `~/.config/tpcloud/networks.json` on Linux (shared by the command and the Linux app, 0600), `~/Library/Application Support/tpcloud/` for the command on a Mac, UserDefaults + Keychain in the Apple app.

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
| A Mac or Linux computer | `tpcloud update` | downloads the command (and the Linux app if installed), checks both, replaces them (sudo once if needed), restarts the sync service; then runs the **new** program (`__offer-host`) to offer, if you're an admin of a host on an older version, updating it too (Enter = yes) |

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
- **Pages stay strict.** Their CSP only lets them talk to their own address; anything between addresses goes through the server (which knows whether home has internet or the browser is at home) or through top-level visits, never by loosening the policy.
- **One of each per person:** one session per browser across the network's addresses, one passkey per network.
- **Pinned dependencies everywhere**: `Cargo.lock` with `=` versions, `package-lock.json` per web app, the services' `requirements.txt`, GitHub Actions by commit SHA.
