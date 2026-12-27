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

Everything I self-host, in one repository. One gateway at a single address where each module is a path (`/store`, `/photos`, `/home`, `/brain`, `/machines`…), one auth service that signs you in once for all of them, native apps for iPhone, Mac and Linux, and the `tpcloud` binary that runs the whole server or connects to it from any computer. Anyone can self-host it with no account, relay or server of mine in between.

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

Every backend binds exclusively to `127.0.0.1` under one `systemd` service (`tpcloud serve`). Caddy sits in front, strips each module's path prefix, checks sessions via `forward_auth` against `auth`, and serves the built Vue web apps directly. Other repositories can plug in as external modules with `tpcloud module add`; [TPMedia](https://github.com/mtaibo/tpmedia) is the first. Nightly online SQLite backups keep the last 14 snapshots of all settings and databases.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/architecture-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/architecture-light.svg" />
  <img alt="TPCloud repository architecture and tech stack across services, web, apple, desktop, cli, site, modules and tphome." src="./assets/architecture-light.svg" width="840" />
</picture>

<p>
  <sub>
    <strong>Browse</strong> &nbsp;·&nbsp;
    <a href="services/auth/">auth</a> &nbsp;·&nbsp;
    <a href="services/gateway/">gateway</a> &nbsp;·&nbsp;
    <a href="services/store/">store</a> &nbsp;·&nbsp;
    <a href="services/brain/">brain</a> &nbsp;·&nbsp;
    <a href="services/machines/">machines</a> &nbsp;·&nbsp;
    <a href="web/">web</a> &nbsp;·&nbsp;
    <a href="apple/">apple</a> &nbsp;·&nbsp;
    <a href="desktop/">desktop</a> &nbsp;·&nbsp;
    <a href="cli/">cli</a> &nbsp;·&nbsp;
    <a href="site/">site</a> &nbsp;·&nbsp;
    <a href="modules/">modules</a> &nbsp;·&nbsp;
    <a href="https://github.com/mtaibo/tphome">tphome</a>
  </sub>
</p>

## How it was built

TPCloud started in July 2026 as a handful of separate Docker repositories (`tpstore`, `tpapp`, `tpadmin`) behind per-service subdomains. Over 735+ commits (`v0.11.5`), it went through several major rewrites: consolidating into a single path-routed monorepo, replacing Docker with a self-contained static Rust binary, and adding a shared second brain. It is built iteratively alongside Claude and Antigravity, staying aligned across sessions through TPCloud's own Brain MCP.

## How to run

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/run-server-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/run-server-light.svg" />
  <img alt="01 Server: Host your cloud on Linux arm64 or x86-64 in three steps: run /install, complete guided setup, stay always online." src="./assets/run-server-light.svg" width="840" />
</picture>

```bash
curl -fsSL https://tpcloud.migueltaibo.com/install | sh
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/run-client-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/run-client-light.svg" />
  <img alt="02 Client: Connect from macOS and Linux in three steps: run /get, sign in automatically on Wi-Fi, use daily for TUI, sync and Brain MCP." src="./assets/run-client-light.svg" width="840" />
</picture>

```bash
curl -fsSL https://tpcloud.migueltaibo.com/get | sh
```

Downloads, alternative setups and the full usage guide live at **[tpcloud.migueltaibo.com](https://tpcloud.migueltaibo.com)**. For the complete architecture and story, see **[migueltaibo.com/tpcloud](https://www.migueltaibo.com/tpcloud)**.

---

<sub>Part of <a href="https://www.migueltaibo.com">migueltaibo.com</a> &nbsp;·&nbsp; <a href="https://github.com/mtaibo">GitHub</a> &nbsp;·&nbsp; <a href="https://tpcloud.migueltaibo.com">Download</a> &nbsp;·&nbsp; <a href="https://github.com/mtaibo/tphome">TPHome</a></sub>
