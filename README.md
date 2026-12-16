<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/hero-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/hero-light.svg" />
  <img alt="TPCloud — A personal cloud in a single Linux binary." src="./assets/hero-light.svg" width="640" />
</picture>

<p>
  <a href="https://tpcloud.migueltaibo.com"><strong>tpcloud.migueltaibo.com</strong></a> &nbsp;·&nbsp;
  <a href="https://www.migueltaibo.com/tpcloud">Full overview</a> &nbsp;·&nbsp;
  <a href="https://github.com/mtaibo/tpcloud/releases">Releases</a> &nbsp;·&nbsp;
  <a href="https://github.com/mtaibo/tphome">TPHome</a>
</p>

Everything I self-host, in one repository. One gateway at a single address where each module is a path (`/store`, `/photos`, `/home`, `/brain`…), one auth service that signs you in once for all of them, native apps for iPhone, Mac and Linux, and the `tpcloud` binary that runs the whole server or connects to it from any computer. Anyone can self-host it with no account, relay or server of mine in between.

<p>
  <sub>
    <strong>Contents</strong> &nbsp;·&nbsp;
    <a href="#why-i-built-it">Why I built it</a> &nbsp;·&nbsp;
    <a href="#what-it-does">What it does</a> &nbsp;·&nbsp;
    <a href="#architecture">Architecture</a> &nbsp;·&nbsp;
    <a href="#how-it-was-built">How it was built</a> &nbsp;·&nbsp;
    <a href="#how-to-run">How to run</a>
  </sub>
</p>

## Why I built it

Every self-hosted service I added to my Raspberry Pi brought its own login, port and reverse-proxy config. I wanted everything on my server to feel like a single, coherent product instead.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/why-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/why-light.svg" />
  <img alt="Why TPCloud was built: one login, fast at home and reached anywhere, one static Linux binary, native on every device." src="./assets/why-light.svg" width="640" />
</picture>

For the full design story, real screenshots and trade-offs, see [migueltaibo.com/tpcloud](https://www.migueltaibo.com/tpcloud).

## What it does

Install one binary on a Raspberry Pi or any Linux machine and you get a private cloud under a single domain — accessible over your LAN (`cloud.local`), Tailscale or Cloudflare Tunnel, with automatic local handoff when you are at home.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/flow-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/flow-light.svg" />
  <img alt="How TPCloud works: Your devices connect over LAN, Tailscale or Cloudflare Tunnel to a single tpcloud binary (Caddy and Auth), which routes Store, Photos, Home and Brain." src="./assets/flow-light.svg" width="640" />
</picture>

| Pillar | What you get |
|---|---|
| **Sign-in & Gateway** | Single sign-on across every route (`/login`, `/accounts`) with Passkeys, password + TOTP and QR approval, plus host-only `__Host-` sessions and strict CSP/HSTS headers. |
| **Store & Photos** | Self-hosted Drive and iCloud Photos replacement (`/store`, `/photos`, `/share`): resumable uploads, thumbnails, PDF viewer, public share links, iPhone background backup and Btrfs/LUKS storage pools. |
| **Home** | Live SVG floor plan (`/home`) driving custom ESP8266 blinds and BK7231N light switches via [TPHome](https://github.com/mtaibo/tphome), whose API and Mosquitto broker ship inside the binary. |
| **Second Brain (MCP)** | Git-backed Markdown knowledge base (`/brain`) exposed to any AI over OAuth 2.1 or stdio MCP (`tpcloud brain install`) with per-branch permissions, tasks, calendars and Store file transfers. |
| **Native clients** | iPhone/Mac app (SwiftUI), Linux app (Rust/`iced`), and the `tpcloud` CLI/TUI with FUSE on-demand folders on Linux and two-way sync on macOS. |

## Architecture

Every backend binds exclusively to `127.0.0.1` under one `systemd` service (`tpcloud serve`). Caddy sits in front, strips each module's path prefix, checks sessions via `forward_auth` against `auth`, and serves the built Vue web apps directly. Nightly online SQLite backups keep the last 14 snapshots of all settings and databases.

| Module | Role | Stack |
|---|---|---|
| **[`services/auth`](services/auth/)** | Passkeys (WebAuthn), TOTP, QR sign-in, sessions, rate limiting and `forward_auth`. | `Python · FastAPI · SQLModel` |
| **[`services/gateway`](services/gateway/)** | Caddy routing, security headers, Bonjour + local CA, Tailscale and Cloudflare Tunnel. | `Caddy · cloudflared · Tailscale` |
| **[`services/store`](services/store/)** | File operations, resumable uploads, thumbnails, photo backup, shares and disk mirror. | `Python · FastAPI · Pillow · ffmpeg` |
| **[`services/brain`](services/brain/)** | Git Markdown tree, FTS5 search, scoped grants, OAuth 2.1 MCP server and Store transfers. | `Python · FastAPI · MCP · dulwich` |
| **[`web/`](web/)** | Shared Apple-style design system ([`web/ui`](web/ui/)) powering all web apps (`store`, `photos`, `home`, `brain`…). | `Vue 3 · Vite · pdf.js · sigma.js` |
| **[`apple/`](apple/)** | Native iPhone and Mac app: files, photo backup, floor plan, host setup and updates. | `Swift · SwiftUI · XcodeGen` |
| **[`desktop/`](desktop/)** | Native Linux app (`tpcloud-app`) for Wayland and X11. | `Rust · iced · rustls` |
| **[`cli/`](cli/)** | Static Linux server binary (embeds Python + tools) and Mac/Linux client, TUI and FUSE sync. | `Rust · ratatui · systemd · Btrfs` |
| **[`site/`](site/)** | [tpcloud.migueltaibo.com](https://tpcloud.migueltaibo.com) downloads and the `/install` and `/get` installers. | `HTML · CSS · Cloudflare Workers` |
| **[`tphome`](https://github.com/mtaibo/tphome)** | Separate home-automation repo bundled into `tpcloud` when Home is enabled. | `C++17 · MQTT · FastAPI` |

## How it was built

TPCloud started in July 2026 as a handful of separate Docker repositories (`tpstore`, `tpapp`, `tpadmin`) behind per-service subdomains. Over 690+ commits (`v0.9.20`), it went through several major rewrites — consolidating into a single path-routed monorepo, replacing Docker with a self-contained static Rust binary, and adding a shared second brain. It is built iteratively alongside multiple AI coding agents (Claude Code, Codex, Gemini) that stay aligned through TPCloud's own Brain MCP.

## How to run

### Server (Linux `arm64` / `x86-64`)

```bash
curl -fsSL https://tpcloud.migueltaibo.com/install | sh
```

Downloads the single static binary (no Docker or system Python needed), sets up `tpcloud.service`, and guides you through disks, modules and network access in the terminal or at `http://cloud.local`. Prefer containers? Run `curl -fsSL https://raw.githubusercontent.com/mtaibo/tpcloud/main/install.sh | bash` (or `cp .env.example .env && docker compose up -d --build`).

### Client (macOS & Linux)

```bash
curl -fsSL https://tpcloud.migueltaibo.com/get | sh
```

Installs the `tpcloud` CLI (and `tpcloud-app` on Linux). Run `tpcloud login` to connect, `tpcloud` for the terminal UI, or `tpcloud brain install` to wire local AI tools to your Brain.

### Building from source

`cli/build.sh` and `cli/build-client.sh` build the binaries inside containers; `desktop/build.sh` builds the Linux app; `apple/` builds with Xcode 27 and [XcodeGen](https://github.com/yonaskolb/XcodeGen) (`make test`, `make app`, `make device`).

For downloads, client setup and the upcoming full usage guide, visit **[tpcloud.migueltaibo.com](https://tpcloud.migueltaibo.com)**. For the complete project write-up, visit **[migueltaibo.com/tpcloud](https://www.migueltaibo.com/tpcloud)**.

---

<sub>Part of <a href="https://www.migueltaibo.com">migueltaibo.com</a> &nbsp;·&nbsp; <a href="https://github.com/mtaibo">GitHub</a> &nbsp;·&nbsp; <a href="https://tpcloud.migueltaibo.com">Download</a> &nbsp;·&nbsp; <a href="https://github.com/mtaibo/tphome">TPHome</a></sub>
