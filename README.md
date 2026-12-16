<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/hero-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/hero-light.svg" />
  <img alt="TPCloud: A personal cloud in a single Linux binary." src="./assets/hero-light.svg" width="840" />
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
  <img alt="Why TPCloud was built: one login, fast at home and reached anywhere, one static Linux binary, native on every device." src="./assets/why-light.svg" width="840" />
</picture>

For the full design story, real screenshots and trade-offs, see [migueltaibo.com/tpcloud](https://www.migueltaibo.com/tpcloud).

## What it does

Install one binary on a Raspberry Pi or any Linux machine and you get a private cloud under a single domain, accessible over your LAN (`cloud.local`), Tailscale or Cloudflare Tunnel, with automatic local handoff when you are at home.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/flow-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/flow-light.svg" />
  <img alt="How TPCloud works: Your devices connect over LAN, Tailscale or Cloudflare Tunnel to a single tpcloud binary (Caddy and Auth), which routes Store, Photos, Home and Brain." src="./assets/flow-light.svg" width="840" />
</picture>

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/pillars-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/pillars-light.svg" />
  <img alt="TPCloud pillars: Sign-in and Gateway, Store and Photos, Home, Second Brain (MCP), and Native clients." src="./assets/pillars-light.svg" width="840" />
</picture>

## Architecture

Every backend binds exclusively to `127.0.0.1` under one `systemd` service (`tpcloud serve`). Caddy sits in front, strips each module's path prefix, checks sessions via `forward_auth` against `auth`, and serves the built Vue web apps directly. Nightly online SQLite backups keep the last 14 snapshots of all settings and databases.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/architecture-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/architecture-light.svg" />
  <img alt="TPCloud repository architecture and tech stack across services, web, apple, desktop, cli, site and tphome." src="./assets/architecture-light.svg" width="840" />
</picture>

<p>
  <sub>
    <strong>Browse</strong> &nbsp;·&nbsp;
    <a href="services/auth/">auth</a> &nbsp;·&nbsp;
    <a href="services/gateway/">gateway</a> &nbsp;·&nbsp;
    <a href="services/store/">store</a> &nbsp;·&nbsp;
    <a href="services/brain/">brain</a> &nbsp;·&nbsp;
    <a href="web/">web</a> &nbsp;·&nbsp;
    <a href="apple/">apple</a> &nbsp;·&nbsp;
    <a href="desktop/">desktop</a> &nbsp;·&nbsp;
    <a href="cli/">cli</a> &nbsp;·&nbsp;
    <a href="site/">site</a> &nbsp;·&nbsp;
    <a href="https://github.com/mtaibo/tphome">tphome</a>
  </sub>
</p>

## How it was built

TPCloud started in July 2026 as a handful of separate Docker repositories (`tpstore`, `tpapp`, `tpadmin`) behind per-service subdomains. Over 690+ commits (`v0.9.20`), it went through several major rewrites: consolidating into a single path-routed monorepo, replacing Docker with a self-contained static Rust binary, and adding a shared second brain. It is built iteratively alongside Claude and Antigravity, staying aligned across sessions through TPCloud's own Brain MCP.

## How to run

<sub><strong>1 · Server</strong> &nbsp;·&nbsp; Linux arm64 or x86-64 (Raspberry Pi, PC or VPS)</sub>

```bash
curl -fsSL https://tpcloud.migueltaibo.com/install | sh
```

Downloads the single static binary (no Docker or Python needed), installs `tpcloud.service` and launches a guided setup in the terminal or at `http://cloud.local` to configure storage disks, modules (Store, Home, Brain) and how the server is reached (LAN, Tailscale or Cloudflare Tunnel).

<sub><strong>2 · Client</strong> &nbsp;·&nbsp; macOS and Linux</sub>

```bash
curl -fsSL https://tpcloud.migueltaibo.com/get | sh
```

Installs the `tpcloud` CLI (plus the native desktop app on Linux) and guides you through signing in to your server. Once signed in, run `tpcloud` for the terminal interface, `tpcloud sync add` for synced folders, or `tpcloud brain install` to connect local AI tools.

<details>
<summary>Docker alternative &amp; building from source</summary>

<br/>

<sub><strong>Docker</strong></sub>

```bash
curl -fsSL https://raw.githubusercontent.com/mtaibo/tpcloud/main/install.sh | bash
```

<sub><strong>From source</strong></sub>

```bash
./cli/build.sh            # Linux server binary (built in container)
./cli/build-client.sh     # Linux client binary
./desktop/build.sh        # Linux desktop app
```

The iPhone and Mac app in [`apple/`](apple/) builds with Xcode 27 and [XcodeGen](https://github.com/yonaskolb/XcodeGen) (`make test`, `make app`, `make device`).

</details>

<br/>

Downloads and full usage guide at **[tpcloud.migueltaibo.com](https://tpcloud.migueltaibo.com)**. Full architecture and story at **[migueltaibo.com/tpcloud](https://www.migueltaibo.com/tpcloud)**.

---

<sub>Part of <a href="https://www.migueltaibo.com">migueltaibo.com</a> &nbsp;·&nbsp; <a href="https://github.com/mtaibo">GitHub</a> &nbsp;·&nbsp; <a href="https://tpcloud.migueltaibo.com">Download</a> &nbsp;·&nbsp; <a href="https://github.com/mtaibo/tphome">TPHome</a></sub>
