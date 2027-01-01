//! `tpcloud`: one file, nothing else to install. On a server it sets TPCloud up, runs it (as a
//! systemd service supervising its own bundled processes) and configures it; on any computer it's a
//! client of a network: sign in, and (admins) run accounts, sessions and the host's updates. Called
//! as `tphome` (a link made while Home is on), it controls the house, here or over the network.

mod client;
#[cfg(feature = "host")]
mod backup;
#[cfg(feature = "host")]
mod cloudflare;
#[cfg(feature = "host")]
mod control;
#[cfg(feature = "host")]
mod discovery;
#[cfg(feature = "host")]
mod engine;
#[cfg(feature = "host")]
mod envfile;
#[cfg(feature = "host")]
mod harden;
mod help;
mod home;
#[cfg(feature = "host")]
mod install;
#[cfg(feature = "host")]
mod localca;
#[cfg(feature = "host")]
mod logs;
mod machine;
#[cfg(feature = "host")]
mod modules;
#[cfg(feature = "host")]
mod network;
#[cfg(feature = "host")]
mod paths;
#[cfg(feature = "host")]
mod platform;
#[cfg(feature = "host")]
mod rollback;
#[cfg(feature = "host")]
mod runtime;
#[cfg(feature = "host")]
mod services;
#[cfg(feature = "host")]
mod setup;
#[cfg(feature = "host")]
mod setup_server;
#[cfg(feature = "host")]
mod status;
#[cfg(feature = "host")]
mod storage;
#[cfg(feature = "host")]
mod supervisor;
#[cfg(feature = "host")]
mod tui;
mod ui;
#[cfg(feature = "host")]
mod uninstall;
#[cfg(feature = "host")]
mod update;
#[cfg(feature = "host")]
mod users;

use anyhow::Result;
use clap::{Parser, Subcommand};
use std::io::IsTerminal;
use std::path::PathBuf;

#[derive(Parser)]
#[command(name = "tpcloud", version, about = "TPCloud from the terminal: sign in to your network and run it, or set up and run a server.", styles = help::styles())]
struct Cli {
    #[command(subcommand)]
    command: Option<Command>,
}

#[derive(Subcommand)]
enum Command {
    /// On a server: what's running, where it's reached, which modules are on. Elsewhere: the network
    /// you're signed in to.
    Status,
    /// Sign in to a TPCloud network (found on this Wi-Fi, or at an address).
    Login {
        /// tpcloud.local, cloud.example.com…; left out: the network in use, or the one found here.
        address: Option<String>,
        /// Sign in with this email and its password, here in the terminal.
        #[arg(long)]
        email: Option<String>,
        /// Offer «later» too (the installer signs in right after installing).
        #[arg(long, hide = true)]
        later: bool,
    },
    /// Sign out of the network in use.
    Logout,
    /// The networks this computer knows; `use <name>` or `remove <name>`.
    Networks {
        /// use or remove
        verb: Option<String>,
        /// The network's name (or its start) or id.
        name: Option<String>,
    },
    /// Who you're signed in as, and where.
    Whoami,
    /// Where you're signed in (each session's device and number); `revoke <number>` signs it out.
    Sessions {
        /// Everyone's sessions, not just yours (admins).
        #[arg(long)]
        all: bool,
        /// `revoke` to close one.
        verb: Option<String>,
        /// The session's number, from the list.
        id: Option<i64>,
    },
    /// Your second brain: `install` connects the AI tools here; also connect other AIs, check, revoke, import.
    Brain {
        #[command(subcommand)]
        action: Option<BrainAction>,
    },
    /// The computers in the network (admins): which are on, in which mode, how they're doing.
    ///
    /// `tpcloud machines <name>` shows one, `add [name]` puts this computer there and
    /// `remove <name>` takes one out.
    #[command(alias = "machine")]
    Machines {
        /// A machine's name, or add or remove.
        verb: Option<String>,
        /// With add, what to call this computer (its own name when left out); with remove, which one.
        name: Option<String>,
    },
    /// The host's TPCloud version (admins); `check` looks for a newer one, `update` installs it.
    Host {
        /// check or update
        action: Option<String>,
    },
    #[cfg(feature = "host")]
    /// Install (or update) this server from this file: needs sudo.
    Install {
        /// Take over a server that ran from tpcloud and tphome clones in this folder, with Docker
        /// (copies their settings and data, removes the old containers, leaves the clones).
        #[arg(long, value_name = "FOLDER")]
        adopt: Option<PathBuf>,
        /// Only install; don't start anything.
        #[arg(long)]
        no_start: bool,
        /// Install this file's version, without looking for a newer one on GitHub.
        #[arg(long)]
        this_file: bool,
    },
    /// On a server: get the latest release and install it (sudo). Elsewhere: update this program.
    Update {
        /// Install the latest release even if it's the version already here.
        #[arg(long)]
        force: bool,
        /// On a server: its external modules too, without asking.
        #[arg(long)]
        all: bool,
        /// On a server: install this tpcloud file instead of looking for a release (--force if
        /// it's an older version).
        #[arg(long, value_name = "FILE", conflicts_with = "all")]
        from: Option<PathBuf>,
    },
    #[cfg(feature = "host")]
    /// Back TPCloud's own data up now (settings and databases, not the files): needs sudo.
    Backup {
        /// Where backups go from now on, every night (best on another disk).
        #[arg(long, value_name = "FOLDER")]
        to: Option<PathBuf>,
        /// Stop the nightly backups (the copies made are kept).
        #[arg(long, conflicts_with = "to")]
        off: bool,
        /// A second folder every backup is copied to as well (best on another disk than the first).
        #[arg(long, value_name = "FOLDER", conflicts_with = "off")]
        copy_to: Option<PathBuf>,
        /// Stop copying backups to the second folder.
        #[arg(long, conflicts_with = "copy_to")]
        copy_off: bool,
        /// List the backups instead of making one.
        #[arg(long, conflicts_with_all = ["to", "off", "copy_to", "copy_off"])]
        list: bool,
    },
    #[cfg(feature = "host")]
    /// Put a backup's settings and databases back (what's there now is backed up first): needs sudo.
    Restore {
        /// The backup's folder (`tpcloud backup --list` shows them).
        backup: PathBuf,
    },
    #[cfg(feature = "host")]
    /// The guided configuration: files, modules, how it's reached, the first account. Needs sudo.
    Setup,
    #[cfg(feature = "host")]
    /// Start everything (systemd).
    Start,
    #[cfg(feature = "host")]
    /// Stop everything; data is kept.
    Stop,
    #[cfg(feature = "host")]
    /// Stop and start again (also picks up changed settings).
    Restart,
    #[cfg(feature = "host")]
    /// A process's log: gateway, auth, store-api, home-api, brain-api, machines-api, mqtt-broker, cloudflared.
    Logs {
        /// The logs to show; every one when left out.
        services: Vec<String>,
        /// Keep following the (last) one.
        #[arg(short, long)]
        follow: bool,
        /// How many lines from the end.
        #[arg(short = 'n', long, default_value_t = 50)]
        lines: usize,
    },
    #[cfg(feature = "host")]
    /// Turn modules on and off, and install external ones.
    Module {
        #[command(subcommand)]
        action: ModuleAction,
    },
    /// Accounts.
    Users {
        #[command(subcommand)]
        action: Option<UsersAction>,
    },
    #[cfg(feature = "host")]
    /// The disks here and the storage pool's state.
    Storage {
        #[command(subcommand)]
        action: Option<StorageAction>,
    },
    /// Delete TPCloud from this computer.
    ///
    /// On a server (sudo) it asks what goes: only the program, or everything (with a backup first,
    /// or nothing kept). Anywhere else, every trace at once. `uninstall` still works too.
    #[command(alias = "uninstall")]
    Delete,
    /// Folders on this computer kept the same as your files in the cloud, both ways.
    Sync {
        #[command(subcommand)]
        action: Option<SyncAction>,
    },
    /// Control the house (the same as the `tphome` command).
    #[command(disable_help_flag = true)]
    Home {
        #[arg(trailing_var_arg = true, allow_hyphen_values = true)]
        args: Vec<String>,
    },
    /// Personal shortcuts (`tpcloud <key>`) for scenes, lights, blinds and commands.
    #[command(alias = "shortcut")]
    Shortcuts {
        #[command(subcommand)]
        action: Option<ShortcutsAction>,
    },
    #[cfg(feature = "host")]
    /// Run everything in the foreground (what the systemd service does).
    #[command(hide = true)]
    Serve,
}

#[derive(Subcommand)]
enum ShortcutsAction {
    /// Every saved shortcut (the same as `tpcloud shortcuts`).
    List,
    /// Create or update a shortcut (guided wizard when no action flags are passed).
    Add {
        /// Short key to run it with (`tpcloud <key>`, e.g. `1` or `dormir`).
        key: Option<String>,
        /// Optional friendly label.
        #[arg(short, long)]
        name: Option<String>,
        /// Run a TPHome scene (id or name); repeatable.
        #[arg(long, value_name = "SCENE")]
        scene: Vec<String>,
        /// Control a light (`ID:on|off|toggle`, e.g. `L0502:off`); repeatable.
        #[arg(long, value_name = "ID:OP")]
        light: Vec<String>,
        /// Control a blind (`ID:up|down|stop|0-100`, e.g. `B0301:0`); repeatable.
        #[arg(long, value_name = "ID:ACTION")]
        blind: Vec<String>,
        /// Run a `tpcloud` subcommand (e.g. `"sync now"`); repeatable.
        #[arg(long, value_name = "ARGS", allow_hyphen_values = true)]
        cmd: Vec<String>,
    },
    /// Run a shortcut by key (same as `tpcloud <key>`).
    Run { key: String },
    /// Remove a shortcut.
    Remove { key: String },
}

#[derive(Subcommand)]
enum SyncAction {
    /// Show your files in a folder (~/TPCloud when left out): on demand, or a full copy.
    Add {
        /// The folder on this computer.
        folder: Option<PathBuf>,
        /// What it mirrors in the cloud: a folder inside yours, or `shared` (default: all your files).
        #[arg(long, value_name = "PATH")]
        remote: Option<String>,
        /// Every file downloaded here, instead of on demand (fetched when opened).
        #[arg(long)]
        full: bool,
    },
    /// Keep a folder (or file) of a folder on demand here for good: it's used a lot.
    Keep {
        /// The path, inside a folder on demand.
        path: PathBuf,
    },
    /// Stop keeping it, and give back the room what was fetched there takes.
    Free {
        /// The path, inside a folder on demand (the folder itself: all of it).
        path: PathBuf,
    },
    /// Make a folder on demand, or a full copy.
    Mode {
        /// The synced folder.
        folder: PathBuf,
        /// `demand` or `full`.
        mode: String,
    },
    /// Stop syncing a folder; its files stay on both sides.
    Remove {
        /// The folder, as you added it.
        folder: PathBuf,
    },
    /// Stop copying anything until `resume`.
    Pause,
    /// Copy again.
    Resume,
    /// Sync every folder once, now, showing what it copies.
    Now,
    /// What the background service runs.
    #[command(hide = true)]
    Run,
}

#[derive(Subcommand)]
enum BrainAction {
    /// The AIs connected to your brain (the same as `tpcloud brain`).
    List,
    /// Connect every AI tool on this computer (Claude Code, Codex, Gemini CLI, Antigravity) to the brain, in one go.
    Install {
        /// Also keep a read-only copy of the brain as Markdown in ~/Brain.
        #[arg(long)]
        copy: bool,
    },
    /// Check that the brain is set up right on this computer.
    Doctor,
    /// Undo `install` on this computer.
    Uninstall {
        /// Also revoke this computer's brain access.
        #[arg(long)]
        revoke: bool,
    },
    /// The brain's overview (what an AI reads first), as this computer's access sees it.
    Overview {
        /// Print it as Claude Code's SessionStart hook expects (what `install` sets up).
        #[arg(long)]
        hook: bool,
    },
    /// Give another AI a token: makes its access and shows how to add it.
    Connect {
        /// What to call it, e.g. "Claude Code on the desktop".
        name: String,
        /// full (reads all but secret notes, writes), read (reads all but private and secret notes; the default) or inbox (only leaves captures).
        #[arg(long)]
        level: Option<String>,
        /// Advanced: a branch it may read, e.g. 'udc/sistemas-operativos' (repeat for more). Makes a custom access.
        #[arg(long, hide_short_help = true)]
        allow: Vec<String>,
        /// Advanced: a branch kept from it even inside an allowed one (repeat for more).
        #[arg(long, hide_short_help = true)]
        deny: Vec<String>,
        /// Advanced: what it may write: none, append (captures and saved sessions), propose (changes you approve) or write.
        #[arg(long, hide_short_help = true)]
        write: Option<String>,
        /// Advanced: let it see private notes too (secret ones never reach any AI).
        #[arg(long, hide_short_help = true)]
        private: bool,
        /// Advanced: let it change the manual for AIs (manual/).
        #[arg(long, hide_short_help = true)]
        system: bool,
        /// What kind of client it is (claude-code, codex, gemini, local…), shown in the panel.
        #[arg(long, default_value = "other")]
        kind: String,
    },
    /// Disconnect an AI: its tokens stop working at once.
    Revoke { grant: String },
    /// Start a new brain from a git bundle, keeping its whole history.
    Import { bundle: std::path::PathBuf },
    /// A copy of the brain as Markdown in a folder here (~/Brain when left out), kept up by the sync service.
    Sync {
        /// The folder for the copy.
        #[arg(long)]
        to: Option<std::path::PathBuf>,
    },
    /// Save Store files or a whole folder here, with this computer's brain access (what its AIs may read).
    Download {
        /// The file or folder in Store, e.g. 'UDC/Q3/SO' or 'store:UDC/Q3/SO/Teoria/Tema1.pdf'.
        path: String,
        /// Where to put them (the current folder when left out). A folder's contents go inside, keeping its layout.
        to: Option<std::path::PathBuf>,
    },
    /// Put local files or a whole folder into Store, with this computer's brain access (where its AIs may upload).
    Upload {
        /// The local file or folder.
        local: std::path::PathBuf,
        /// Where in Store, e.g. 'UDC/Q3/SO/' (ending in '/': into that folder) or 'UDC/Q3/SO/notes.pdf'.
        path: String,
        /// Replace files that are already there.
        #[arg(long)]
        overwrite: bool,
    },
    /// The brain as an MCP server over stdio, for AI tools on this computer (what `install` connects them to).
    Mcp,
    /// The old name of `install`.
    #[command(hide = true)]
    SetupAgents {
        /// Don't keep a local copy in ~/Brain.
        #[arg(long)]
        no_copy: bool,
    },
}

#[cfg(feature = "host")]
#[derive(Subcommand)]
enum ModuleAction {
    /// Which modules there are and which are on, external ones too.
    List,
    /// Turn a module on (store, home, brain, machines): needs sudo.
    Enable { module: String },
    /// Turn a module off, keeping its data: needs sudo.
    Disable { module: String },
    /// Install an external module: owner/repo (its newest release), owner/repo@1.2.0, or a folder
    /// or .tar.gz on this machine. Needs sudo.
    Add { source: String },
    /// Update one external module, or all of them, to the newest release (one installed from a
    /// folder with no releases, from that folder). Needs sudo.
    Update { module: Option<String> },
    /// Remove an external module, keeping its data unless --purge. Storage folders (a media
    /// library) are never deleted. Needs sudo.
    Remove {
        module: String,
        /// Delete its data and its system user too.
        #[arg(long)]
        purge: bool,
    },
}

#[cfg(feature = "host")]
#[derive(Subcommand)]
enum StorageAction {
    /// The disks and the pool (the same as `tpcloud storage`).
    List,
    /// Add an empty disk to the pool (erases it): needs sudo.
    Add { disk: String },
    /// Check every block of the pool now and repair what a mirror can: needs sudo.
    Scrub,
    /// Set the pool's error counts back to zero, once its disks have been checked: needs sudo.
    Clear,
    /// Open the encrypted pool's disks (what the boot does).
    #[command(hide = true)]
    Unlock,
}

#[derive(Subcommand)]
enum UsersAction {
    /// Every account.
    List,
    /// A new account (asks for its password).
    Add {
        email: String,
        /// Make it an admin.
        #[arg(long)]
        admin: bool,
    },
    /// Delete an account (asks to confirm).
    Remove { email: String },
    /// Make an account an admin, or stop it being one.
    Admin { email: String },
    /// Remove an account's two-step verification: it sets it up again at its next password sign-in
    /// (a lost authenticator, or a restore without its keys). On the server only.
    ResetTotp { email: String },
    /// Let an account's password and codes work again after three wrong tries locked them for a day.
    /// On the server only.
    Unlock { email: String },
}

fn main() {
    // A closed pipe (`tpcloud status | head`) ends the program quietly, like any other command.
    unsafe { libc::signal(libc::SIGPIPE, libc::SIG_DFL) };
    // Run by `tpcloud update` right after it replaced itself, so the host's part is this new
    // version's (the process that did the update is still the old program).
    let args: Vec<String> = std::env::args().collect();
    if args.get(1).map(String::as_str) == Some(client::OFFER_HOST) {
        client::offer_host_update(args.get(2).map(String::as_str).unwrap_or(""));
        return;
    }
    if let Err(err) = run() {
        ui::warn(&format!("{err:#}"));
        std::process::exit(1);
    }
}

/// This computer is a TPCloud server (its settings are here).
fn host_here() -> bool {
    #[cfg(feature = "host")]
    {
        paths::env_file().exists()
    }
    #[cfg(not(feature = "host"))]
    {
        false
    }
}

fn run() -> Result<()> {
    let args: Vec<String> = std::env::args().collect();
    let called_as = args
        .first()
        .and_then(|a| std::path::Path::new(a).file_name().map(|n| n.to_string_lossy().into_owned()))
        .unwrap_or_default();
    if called_as == "tphome" {
        return home::run(args);
    }
    if args.len() == 2 && matches!(args[1].as_str(), "-h" | "--help" | "help") {
        help::print(host_here());
        return Ok(());
    }
    // Quick shortcut invocation (`tpcloud 1`, `tpcloud dormir`…): checked before clap when the
    // argument isn't a flag or a built-in command name.
    if args.len() == 2 && !args[1].starts_with('-') && !client::shortcuts::is_reserved(&args[1]) {
        if let Some(sc) = client::shortcuts::find(&args[1]) {
            return client::shortcuts::run_cli(&sc);
        }
    }
    let cli: Cli = help::parse(args);
    match cli.command {
        #[cfg(feature = "host")]
        None if host_here() && std::io::stdout().is_terminal() && std::io::stdin().is_terminal() => tui::run(),
        #[cfg(feature = "host")]
        None | Some(Command::Status) if host_here() => status::print(),
        None if client::signed_in() && std::io::stdout().is_terminal() && std::io::stdin().is_terminal() => client::open(),
        None | Some(Command::Status) | Some(Command::Whoami) => {
            if client::signed_in() {
                client::whoami()
            } else {
                println!("Not signed in to any network: `tpcloud login`. `tpcloud --help` lists everything.");
                Ok(())
            }
        }
        Some(Command::Login { address, email, later }) => client::login(address, email, later),
        Some(Command::Logout) => client::logout(),
        Some(Command::Networks { verb, name }) => match (verb.as_deref(), name) {
            (None, _) => client::networks(None),
            (Some(v @ ("use" | "remove")), Some(n)) => client::networks(Some((v.to_string(), n))),
            _ => anyhow::bail!("`tpcloud networks`, `tpcloud networks use <name>` or `tpcloud networks remove <name>`"),
        },
        Some(Command::Sessions { all, verb, id }) => match (verb.as_deref(), id) {
            (None, _) => client::sessions(all, None),
            (Some("revoke"), Some(id)) => client::sessions(all, Some(id)),
            _ => anyhow::bail!("`tpcloud sessions [--all]` or `tpcloud sessions [--all] revoke <id>`"),
        },
        Some(Command::Brain { action }) => match action {
            None | Some(BrainAction::List) => client::brain::list(),
            Some(BrainAction::Install { copy }) => client::brain::install(copy),
            Some(BrainAction::Doctor) => client::brain::doctor(),
            Some(BrainAction::Uninstall { revoke }) => client::brain::uninstall(revoke),
            Some(BrainAction::Overview { hook }) => client::brain::overview(hook),
            Some(BrainAction::Connect { name, level, allow, deny, write, private, system, kind }) => {
                client::brain::connect_ai(client::brain::Connect { name, level, allow, deny, write, private, system, kind })
            }
            Some(BrainAction::Revoke { grant }) => client::brain::revoke(&grant),
            Some(BrainAction::Import { bundle }) => client::brain::import(&bundle),
            Some(BrainAction::Sync { to }) => client::brain::sync(to.as_deref()),
            Some(BrainAction::Download { path, to }) => client::brain::download(&path, to.as_deref()),
            Some(BrainAction::Upload { local, path, overwrite }) => client::brain::upload(&local, &path, overwrite),
            Some(BrainAction::Mcp) => client::brain::mcp(),
            Some(BrainAction::SetupAgents { no_copy }) => client::brain::setup_agents(!no_copy),
        },
        Some(Command::Machines { verb, name }) => client::machines::command(verb.as_deref(), name.as_deref()),
        Some(Command::Host { action }) => match action.as_deref() {
            None | Some("check") | Some("update") => client::host(action.as_deref()),
            Some(other) => anyhow::bail!("{other}? `tpcloud host`, `tpcloud host check` or `tpcloud host update`"),
        },
        #[cfg(feature = "host")]
        Some(Command::Update { force, all, from }) if host_here() => update::command(force, all, from),
        Some(Command::Update { from: Some(_), .. }) => anyhow::bail!("--from is for a server: run it there"),
        Some(Command::Update { .. }) => client::self_update(),
        // Only the server itself opens a locked account, whoever the command is signed in as.
        #[cfg(feature = "host")]
        Some(Command::Users { action: Some(UsersAction::Unlock { email }) }) if host_here() => {
            install::require_root("Unlocking an account")?;
            users::unlock(&email)
        }
        // Accounts: over the network when signed in to one; on a server, also right here.
        Some(Command::Users { action }) if client::signed_in() || !host_here() => client::users(match action {
            None | Some(UsersAction::List) => client::UsersRemote::List,
            Some(UsersAction::Add { email, admin }) => client::UsersRemote::Add { email, admin },
            Some(UsersAction::Remove { email }) => client::UsersRemote::Remove { email },
            Some(UsersAction::Admin { email }) => client::UsersRemote::Admin { email },
            Some(UsersAction::ResetTotp { .. }) => anyhow::bail!("two-step verification is reset on the server itself: `sudo tpcloud users reset-totp <email>` there"),
            Some(UsersAction::Unlock { .. }) => anyhow::bail!("an account is unlocked on the server itself: `sudo tpcloud users unlock <email>` there"),
        }),
        #[cfg(feature = "host")]
        Some(Command::Users { action }) => match action {
            None | Some(UsersAction::List) => users::print_list(),
            Some(UsersAction::Add { email, admin }) => {
                install::require_root("Adding accounts")?;
                let password = ui::secret("Password for the new account (12 characters or more)")?;
                users::add(&email, &password, admin)
            }
            Some(UsersAction::ResetTotp { email }) => {
                install::require_root("Resetting two-step verification")?;
                users::reset_totp(&email)
            }
            Some(_) => anyhow::bail!("removing accounts and changing roles is done signed in: `tpcloud login`, then again"),
        },
        #[cfg(not(feature = "host"))]
        Some(Command::Users { .. }) => unreachable!(),
        Some(Command::Sync { action }) => match action {
            None => client::sync::status(),
            Some(SyncAction::Add { folder, remote, full }) => client::sync::add(folder, remote, full),
            Some(SyncAction::Keep { path }) => client::sync::keep(&path),
            Some(SyncAction::Free { path }) => client::sync::free(&path),
            Some(SyncAction::Mode { folder, mode }) => client::sync::mode(&folder, &mode),
            Some(SyncAction::Remove { folder }) => client::sync::remove(&folder),
            Some(SyncAction::Pause) => client::sync::set_paused(true),
            Some(SyncAction::Resume) => client::sync::set_paused(false),
            Some(SyncAction::Now) => client::sync::now(),
            Some(SyncAction::Run) => client::sync::run(),
        },
        Some(Command::Home { args: rest }) => home::run(std::iter::once("tphome".to_string()).chain(rest)),
        Some(Command::Shortcuts { action }) => match action {
            None | Some(ShortcutsAction::List) => client::shortcuts::list_cli(),
            Some(ShortcutsAction::Add { key, name, scene, light, blind, cmd }) => {
                client::shortcuts::add_cli(key, name, scene, light, blind, cmd)
            }
            Some(ShortcutsAction::Run { key }) => client::shortcuts::run_by_key_cli(&key),
            Some(ShortcutsAction::Remove { key }) => client::shortcuts::remove_cli(&key),
        },
        #[cfg(feature = "host")]
        Some(Command::Install { adopt, no_start, this_file }) => install::install(adopt, !no_start, this_file),
        #[cfg(feature = "host")]
        Some(Command::Backup { list: true, .. }) => backup::print_list(),
        #[cfg(feature = "host")]
        Some(Command::Backup { to, off, copy_to, copy_off, .. }) => backup::command(to, off, copy_to, copy_off),
        #[cfg(feature = "host")]
        Some(Command::Restore { backup: copy }) => backup::restore(&copy),
        #[cfg(feature = "host")]
        Some(Command::Setup) => {
            setup::run()?;
            if platform::service::running() {
                platform::service::restart()?;
            } else {
                platform::service::start()?;
            }
            Ok(())
        }
        #[cfg(feature = "host")]
        Some(Command::Start) => {
            install::require_root("Starting")?;
            platform::service::start()?;
            ui::done("Started.");
            Ok(())
        }
        #[cfg(feature = "host")]
        Some(Command::Stop) => {
            install::require_root("Stopping")?;
            platform::service::stop()?;
            ui::done("Stopped. Data is kept.");
            Ok(())
        }
        #[cfg(feature = "host")]
        Some(Command::Restart) => {
            install::require_root("Restarting")?;
            platform::service::restart()?;
            ui::done("Restarted.");
            Ok(())
        }
        #[cfg(feature = "host")]
        Some(Command::Logs { services, follow, lines }) => logs::show(&services, lines, follow),
        #[cfg(feature = "host")]
        Some(Command::Module { action }) => match action {
            ModuleAction::List => module_list(),
            ModuleAction::Enable { module } => install::set_module(&module, true),
            ModuleAction::Disable { module } => install::set_module(&module, false),
            ModuleAction::Add { source } => modules::add(&source),
            ModuleAction::Update { module } => modules::update(module.as_deref()),
            ModuleAction::Remove { module, purge } => modules::remove(&module, purge),
        },
        #[cfg(feature = "host")]
        Some(Command::Storage { action }) => match action {
            None | Some(StorageAction::List) => storage::print(),
            Some(StorageAction::Add { disk }) => storage::add(&disk),
            Some(StorageAction::Scrub) => storage::scrub_now(),
            Some(StorageAction::Clear) => storage::clear(),
            Some(StorageAction::Unlock) => storage::unlock(),
        },
        #[cfg(feature = "host")]
        Some(Command::Delete) if host_here() || std::path::Path::new(platform::APP_DIR).exists() => uninstall::run(),
        Some(Command::Delete) => client::uninstall(),
        #[cfg(feature = "host")]
        Some(Command::Serve) => supervisor::serve(),
    }
}

#[cfg(feature = "host")]
fn module_list() -> Result<()> {
    let on = install::modules();
    for (name, what) in [("store", "files, photo backup and share links"), ("home", "blinds and lights, with tphome's switches"), ("brain", "the second brain: notes any AI reads and writes through MCP"), ("machines", "your computers: which are on, in which mode and how they're doing")] {
        let enabled = on.iter().any(|m| m == name);
        println!("  {} {:<8} {}", if enabled { ui::green("●") } else { ui::dim("○") }, name, ui::dim(what));
    }
    modules::print_list();
    Ok(())
}
