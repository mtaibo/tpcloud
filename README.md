<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/hero-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/hero-light.svg" />
  <img alt="TPCloud — A personal cloud in a single Linux binary." src="./assets/hero-light.svg" width="640" />
</picture>

<p>
  <a href="https://tpcloud.migueltaibo.com"><strong>tpcloud.migueltaibo.com</strong></a> &nbsp;·&nbsp;
  <a href="https://github.com/mtaibo/tpcloud/releases">Releases</a> &nbsp;·&nbsp;
  <a href="https://www.migueltaibo.com/tpcloud">Read more</a> &nbsp;·&nbsp;
  <a href="https://github.com/mtaibo/tphome">TPHome</a>
</p>

Everything I self-host, in one repository. One gateway at a single address where each module is a path (`/store`, `/photos`, `/home`, `/brain`…), one auth service that signs you in once for all of them, native apps for iPhone, Mac and Linux, and the `tpcloud` binary that runs the whole server or connects to it from any computer. Anyone can self-host it with no account, relay or server of mine in between.

## Why I built it

Every service I added to my Raspberry Pi needed its own login, port and reverse-proxy config. I wanted it to behave like a single cloud instead:

- **One login** — sign in once at `/login` and every module behind the gateway knows who you are.
- **Reached your way** — auto-discovered on LAN with its own CA (`cloud.local`), private over Tailscale, or public through a Cloudflare Tunnel; any combination, zero open ports required.
- **Fast at home** — native apps and the browser service worker route straight to the LAN host (~16 ms vs ~180 ms through the tunnel) and fall back seamlessly when you leave.
- **Native everywhere** — iPhone, Mac and Linux apps plus the `tpcloud` CLI/TUI, each managing multiple networks like Mail manages accounts.
- **One static binary** — embeds Python, Caddy, Mosquitto, ffmpeg and disk tools under one `systemd` unit; no Docker required.

## What's inside

| Module | What it does | Stack |
|---|---|---|
| **[`services/auth`](services/auth/)** | Passkeys (WebAuthn), password + TOTP, QR sign-in approval, host-only sessions, rate limiting and `forward_auth`. | `Python · FastAPI · SQLModel` |
| **[`services/gateway`](services/gateway/)** | Caddy reverse proxy, strict security headers, Bonjour + local CA (`cloud.local`), Tailscale TLS and Cloudflare Tunnel. | `Caddy · cloudflared · Tailscale` |
| **[`services/store`](services/store/)** | Drive and iCloud Photos replacement on your own disk: resumable uploads, thumbnails, albums, public shares and disk mirror. | `Python · FastAPI · Pillow · ffmpeg` |
| **[`services/brain`](services/brain/)** | Git-backed Markdown second brain over MCP + OAuth 2.1 with per-branch grants, Store transfers, Grade sync and monitors. | `Python · FastAPI · MCP · dulwich · FTS5` |
| **[`web/`](web/)** | Shared iOS-styled design system ([`web/ui`](web/ui/)) powering `login`, `accounts`, `cloud`, `store`, `photos`, `share`, `home`, `brain`, `setup` and `trust`. | `Vue 3 · Vite · pdf.js · sigma.js` |
| **[`apple/`](apple/)** | Native iPhone and Mac app: files, background iPhone photo backup, live floor plan, host setup and server updates (TestFlight). | `Swift · SwiftUI · XcodeGen` |
| **[`desktop/`](desktop/)** | Native Linux app (`tpcloud-app`) for Wayland and X11: networks, files, photos, home and server admin. | `Rust · iced · rustls` |
| **[`cli/`](cli/)** | Single static Linux server binary and Mac/Linux client: terminal UI, FUSE on-demand sync, Btrfs/LUKS pools, backups and `brain` tooling. | `Rust · ratatui · systemd · Btrfs` |
| **[`site/`](site/)** | [tpcloud.migueltaibo.com](https://tpcloud.migueltaibo.com) download page plus the `/install` and `/get` one-line installers. | `HTML · CSS · Canvas · Cloudflare` |
| **[`tphome`](https://github.com/mtaibo/tphome)** | Separate repo for ESP8266 blinds and BK7231N light switches; its FastAPI backend bundles into `tpcloud` and drives [`web/home`](web/home/). | `C++17 · MQTT · FastAPI` |

## Architecture

```
                      Internet · Tailscale · LAN
                                  │
                     ┌────────────▼────────────┐
                     │     gateway (Caddy)     │───────▶ auth
                     │     routes by path      │ check   passkeys · TOTP · QR
                     └────────────┬────────────┘ session sessions · admin
                                  │
     ┌────────┬──────────┬────────┼────────┬──────────┬────────┬────────┐
     ▼        ▼          ▼        ▼        ▼          ▼        ▼        ▼
   /login  /accounts     /     /store   /photos    /share   /brain   /home
                                                                     (tphome)
```

| Path | Service | Auth |
|---|---|---|
| `/login` | Sign-in page | — |
| `/` | Dashboard | Yes |
| `/accounts` | Profile, passkeys, 2FA, devices, activity and server admin | Yes |
| `/auth` | Auth API and `/.well-known/tpcloud` network card | — |
| `/store` | [Store](web/store/) file browser and PDF viewer (`/store/api`) | Yes |
| `/photos` | [Photos](web/photos/) gallery backed up from iPhone (`/store/api`) | Yes |
| `/share` | [Public share links](web/share/) (`/share/api`) | — |
| `/home` | [Home](web/home/) floor plan and [tphome](https://github.com/mtaibo/tphome) backend (`/home/api`) | Yes |
| `/brain` | [Brain](web/brain/) graph UI (`/brain/api`) and AI endpoint (`/brain/mcp`) | Yes · OAuth / Token |

Caddy strips each module's prefix before forwarding, so internal services keep clean `/api/...` routes. All backends bind exclusively to `127.0.0.1` under one `systemd` unit (`tpcloud serve`); when Home is enabled, Mosquitto and `/firmware` also listen on the LAN for switches.

## How it works

```
Browser opens /store
        │
        ▼
Caddy calls auth via forward_auth
        │
        ├── unauthenticated ─▶ /login (return path kept in short-lived cookie)
        │                          │
        │                          ▼
        │                      passkey, password + TOTP, or QR approval
        │                          │
        │                          ▼
        │                      auth sets host-only __Host- cookie ──▶ /store
        │
        └── valid session ───▶ proxied to store-api (prefix stripped)
```

### Sign-in and sessions

- **Methods** — Passkeys (WebAuthn, default on web), bcrypt password + TOTP (used by native apps), QR code approved from a signed-in phone (2-minute TTL), and `tpcloud login` from the terminal.
- **Unified across addresses** — signing in on `cloud.local` or the public domain carries the same session to the other, so it shows once in Devices and signing out ends both. At home, a service worker routes heavy Store/Photos traffic straight to `cloud.local`.
- **Lifetimes and audit** — sliding 30-day web sessions (12 h without "keep me signed in") and 90-day native bearer tokens, individually revocable by ID, with a 6-month activity log (device, IP, optional GeoIP).

### Security

- **Host-only `__Host-` cookie** — `Secure`, `HttpOnly`, `SameSite=Lax`, unreadable and unwritable from any other origin or subdomain.
- **Abuse controls** — 5 failed passwords per account (or 20 per IP) in 15 minutes trigger a lockout; 5 wrong TOTP codes discard the partial session; timing-safe responses prevent email enumeration.
- **Strict headers and isolation** — HSTS, strict CSP, `nosniff`, `SAMEORIGIN`, sandboxed user uploads so uploaded HTML cannot execute scripts, and zero public API docs or OpenAPI schemas.

### Second brain (MCP)

[`services/brain`](services/brain/) stores personal context, projects, tasks, calendars, monitors and logs as Markdown under git (`dulwich`) with SQLite FTS5 search. Any AI connects over OAuth 2.1 (`/brain/mcp`) or stdio (`tpcloud brain install` wires Claude Code, Codex, Gemini CLI and Antigravity automatically). Access is scoped per branch and permission level (`full`, `read`, `inbox` or custom), `secret` notes are never exposed, Store binary transfers use one-time links or `tpcloud brain download/upload`, and every write is a git commit you can undo.

### Storage, sync and backups

- **Disk pools** — point Store at an existing mount or let setup format disks into a Btrfs pool (single, RAID1, RAID10) with optional LUKS encryption and monthly scrubs (`tpcloud storage`).
- **Nightly backups** — online SQLite backups of all settings and databases (14 kept, optional second-disk copy via `tpcloud backup --copy-to`), plus Store's disk mirror for user files.
- **Client sync** — on Linux, `tpcloud sync` mounts on-demand FUSE folders (fetched when opened, pin with `keep`, reclaim with `free`); on macOS it runs continuous two-way sync via `launchd`.

## Tech stack

| Layer | Technology |
|---|---|
| **Services** | Python · FastAPI · SQLModel · SQLite (FTS5) · dulwich · Pillow · ffmpeg |
| **Auth** | WebAuthn (`webauthn`) · TOTP (`pyotp`) · bcrypt · OAuth 2.1 |
| **Gateway & Exposure** | Caddy (`forward_auth`, local CA) · Cloudflare Tunnel · Tailscale |
| **Web apps** | Vue 3 · Vite · pdf.js · sigma.js |
| **Native apps** | Swift · SwiftUI (iOS, macOS) · Rust · iced (Linux) |
| **Server & CLI** | Static Rust binary · ratatui · rustls · systemd · Btrfs · LUKS · FUSE |
| **Site & Releases** | Cloudflare Workers static assets · GitHub Actions (`arm64`, `x86-64`, universal macOS) |

## How to run

### Server (single binary)

On any Linux machine (`arm64` or `x86-64`, e.g. Raspberry Pi or VPS):

```bash
curl -fsSL https://tpcloud.migueltaibo.com/install | sh
```

Downloads the static binary (no Docker or system Python needed), unpacks the runtime to `/opt/tpcloud`, stores state in `/var/lib/tpcloud`, installs `tpcloud.service`, and walks through storage, modules and network setup in the terminal or via `http://cloud.local`. Migrating from Docker uses `sudo tpcloud install --adopt <folder>`.

| Command | What it does |
|---|---|
| `tpcloud` | Terminal UI: status, Home, accounts, modules, logs and setup |
| `tpcloud status` · `logs [service] [-f]` | Running services, addresses, modules and live logs |
| `tpcloud update [--force]` | Fetch latest verified release (SHA-256) and update in place |
| `tpcloud module list \| enable \| disable <name>` | Toggle `store`, `home` or `brain` |
| `tpcloud backup [--to \| --copy-to <dir>]` · `restore` | Run, list, mirror or restore database backups |
| `tpcloud storage [add <disk> \| scrub]` | Inspect Btrfs/LUKS pool health, grow or scrub |
| `tpcloud users [add <email> --admin]` | Manage accounts |
| `tpcloud delete` | Uninstall cleanly, keeping data or backing up first |
| `tphome` | Inspect and control blinds and lights locally |

### Client (macOS and Linux)

```bash
curl -fsSL https://tpcloud.migueltaibo.com/get | sh
```

Installs the `tpcloud` CLI (and `tpcloud-app` on Linux) and guides sign-in.

| Command | What it does |
|---|---|
| `tpcloud login [address]` · `networks` | Discover on LAN or connect by address; switch networks |
| `tpcloud sync add [dir] [--full]` · `keep` · `free` | On-demand FUSE (Linux) or two-way synced folders |
| `tpcloud brain install \| doctor \| uninstall` | Wire local AI tools to Brain MCP |
| `tpcloud brain connect <name> --level full\|read\|inbox` | Mint a scoped token for an external AI (`revoke` to cut it) |
| `tpcloud brain download \| upload` | Transfer Store files/folders using this machine's Brain grant |
| `tpcloud host [check \| update]` · `sessions` | Check/update the server and manage active sessions (admins) |

### Docker alternative

```bash
curl -fsSL https://raw.githubusercontent.com/mtaibo/tpcloud/main/install.sh | bash
```

Or manually:

```bash
git clone https://github.com/mtaibo/tpcloud && cd tpcloud
cp .env.example .env
docker compose up -d --build
OWNER_EMAIL=you@example.com OWNER_PASSWORD=... docker compose run --rm -e OWNER_EMAIL -e OWNER_PASSWORD auth python scripts/bootstrap.py
```

Enable modules via `COMPOSE_PROFILES=store,brain,home,tunnel`. If using [tphome](https://github.com/mtaibo/tphome), clone it alongside this folder so it joins the `tpcloud_gateway` network.

### Building from source

- **Server & CLI**: `cli/build.sh` (server binary) and `cli/build-client.sh` (Linux client) build inside containers; `cli/release.sh` validates, bumps and triggers the GitHub Actions release workflow.
- **Apple app** (`apple/`, Xcode 27 + [XcodeGen](https://github.com/yonaskolb/XcodeGen)): `make build` / `make test` for Swift packages; copy `App/Config/Local.xcconfig.example` to `App/Config/Local.xcconfig` with `DEVELOPMENT_TEAM`, then `make open`, `make app` (macOS) or `make device` (iPhone).
- **Linux desktop app**: `desktop/build.sh` produces a standalone `tpcloud-app-linux-<arch>` binary.

---

<sub>Part of <a href="https://www.migueltaibo.com">migueltaibo.com</a> &nbsp;·&nbsp; <a href="https://github.com/mtaibo">GitHub</a> &nbsp;·&nbsp; <a href="https://github.com/mtaibo/tphome">TPHome</a> &nbsp;·&nbsp; <a href="https://github.com/mtaibo/grade">Grade</a></sub>
