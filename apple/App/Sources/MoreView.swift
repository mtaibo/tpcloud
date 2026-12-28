import SwiftUI
import TPCloudFeature
import TPCore
import TPUI

private enum MoreDestination: Hashable {
    case brain
    case machines
    case dot
    #if os(iOS)
    case filesBridge
    case health
    #endif
    case account
    case networks
    case server
    case terminal
}

/// The fourth tab: Brain preview, Machines, the server's external modules, Files & iCloud integration (iOS), Account, Server, Terminal,
/// Networks, and Sign Out.
struct MoreView: View {
    @ObservedObject var networks: NetworkStore
    @ObservedObject var session: AuthSession
    let profile: UserProfile
    let accountClient: CloudAccountClient
    let storeClient: StoreClient
    let brainClient: BrainClient
    let resetSignal: Int
    #if os(iOS)
    let icloudSync: ICloudFolderSyncStore
    #endif

    @State private var path = NavigationPath()
    @State private var isConfirmingSignOut = false

    var body: some View {
        NavigationStack(path: $path) {
            List {
                Section {
                    HStack(spacing: 14) {
                        Text(initials)
                            .font(.title2.weight(.semibold))
                            .foregroundStyle(.white)
                            .frame(width: 56, height: 56)
                            .background(.tint, in: .circle)
                            .accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(profile.displayName.isEmpty ? profile.email : profile.displayName)
                                .font(.headline)
                            Text(profile.email)
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .padding(.vertical, 4)
                    .accessibilityElement(children: .combine)
                }

                Section {
                    if profile.has("brain") {
                        NavigationLink(value: MoreDestination.brain) {
                            row("Brain", detail: "Notes, tasks & AI inbox", symbol: "brain.head.profile", tint: .purple)
                        }
                    }
                    if profile.isAdmin, profile.has("machines") {
                        NavigationLink(value: MoreDestination.machines) {
                            row("Machines", detail: "Which computers are on & how they’re doing", symbol: "desktopcomputer", tint: .indigo)
                        }
                    }

                    if hasDot {
                        NavigationLink(value: MoreDestination.dot) {
                            row("TPDot", detail: "Your computers & their Claude sessions", symbol: "terminal", tint: .indigo)
                        }
                    }

                    #if os(iOS)
                    NavigationLink(value: MoreDestination.filesBridge) {
                        row("Files & Sync", detail: "Apple Files, Downloads & iCloud Drive", symbol: "externaldrive.badge.icloud", tint: .blue)
                    }

                    NavigationLink(value: MoreDestination.health) {
                        row("Health", detail: "Weight, workouts, sleep & activity to Brain", symbol: "heart.fill", tint: .pink)
                    }
                    #endif
                }

                if !externalModules.isEmpty {
                    Section {
                        ForEach(externalModules, id: \.module.id) { module, url in
                            Link(destination: url) {
                                HStack {
                                    row(
                                        module.title ?? module.name, detail: module.description ?? "",
                                        symbol: Self.symbol(module.icon), tint: Self.tint(module.tint)
                                    )
                                    Spacer(minLength: 8)
                                    Image(systemName: "arrow.up.right")
                                        .font(.footnote.weight(.semibold))
                                        .foregroundStyle(.tertiary)
                                        .accessibilityHidden(true)
                                }
                            }
                            .foregroundStyle(.primary)
                        }
                    } footer: {
                        Text("Modules installed on your server. They open in the browser.")
                    }
                }

                Section {
                    NavigationLink(value: MoreDestination.account) {
                        Label("Account", systemImage: "person.crop.circle")
                    }
                    if profile.isAdmin {
                        NavigationLink(value: MoreDestination.server) {
                            Label("Server", systemImage: "server.rack")
                        }
                    }
                    NavigationLink(value: MoreDestination.terminal) {
                        Label("Terminal", systemImage: "terminal")
                    }
                    NavigationLink(value: MoreDestination.networks) {
                        LabeledContent {
                            Text(networks.current?.name ?? "")
                        } label: {
                            Label("Network", systemImage: "network")
                        }
                    }
                }

                Section {
                    Button("Sign Out", role: .destructive) {
                        isConfirmingSignOut = true
                    }
                } footer: {
                    Text(versionText)
                        .frame(maxWidth: .infinity)
                        .padding(.top, 8)
                }
            }
            .navigationTitle("More")
            .navigationDestination(for: MoreDestination.self) { destination in
                switch destination {
                case .brain:
                    BrainPreviewView(client: brainClient)
                case .machines:
                    MachinesView(client: MachinesClient())
                case .dot:
                    DotView(client: DotClient(), page: passkeyAddress)
                #if os(iOS)
                case .filesBridge:
                    FilesBridgeView(
                        storeClient: storeClient,
                        rootPath: "users/\(profile.email)",
                        icloudSync: icloudSync
                    )
                case .health:
                    HealthSyncView()
                #endif
                case .account: AccountView(accountClient: accountClient)
                case .networks: NetworksView(networks: networks)
                case .server: ServerView(accountClient: accountClient)
                case .terminal: TerminalView()
                }
            }
            .confirmationDialog("Sign out of TPCloud?", isPresented: $isConfirmingSignOut, titleVisibility: .visible) {
                Button("Sign Out", role: .destructive) {
                    Task {
                        await FinderLocations.remove(networks.currentID)
                        await session.signOut()
                    }
                }
            }
        }
        .onChange(of: resetSignal) {
            path = NavigationPath()
        }
    }

    private func row(_ title: String, detail: String, symbol: String, tint: Color) -> some View {
        Label {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.body.weight(.medium))
                if !detail.isEmpty {
                    Text(detail).font(.caption).foregroundStyle(.secondary)
                }
            }
        } icon: {
            Image(systemName: symbol).foregroundStyle(tint)
        }
    }

    /// The server's own extra modules that have a page on it.
    private var externalModules: [(module: ExternalModule, url: URL)] {
        (profile.externalModules ?? []).compactMap { module in
            hasDot && module.name == DotClient.module ? nil : module.url(on: .current).map { (module, $0) }
        }
    }

    /// TPDot has its own screen here instead of its web page.
    private var hasDot: Bool {
        profile.isAdmin && profile.externalModules?.contains { $0.name == DotClient.module } == true
    }

    /// Passkeys belong to the network's public name, when it has one.
    private var passkeyAddress: URL {
        networks.current?.addresses.first { $0.kind == "public" }?.url ?? TPServer.current.url
    }

    /// TPCloud's icon names (`web/ui/Icon.vue`) as SF Symbols; a module may also give a symbol's
    /// own name, and one that doesn't exist falls back to the generic icon.
    private static func symbol(_ icon: String?) -> String {
        guard let icon else { return "app" }
        let known = ["desktop": "desktopcomputer", "laptop": "laptopcomputer", "server": "server.rack",
                     "database": "cylinder.split.1x2", "chart": "chart.bar", "download": "arrow.down.circle",
                     "list": "list.bullet", "pages": "doc.on.doc", "location": "location.fill"]
        let name = known[icon] ?? icon
        #if os(macOS)
        let exists = NSImage(systemSymbolName: name, accessibilityDescription: nil) != nil
        #else
        let exists = UIImage(systemName: name) != nil
        #endif
        return exists ? name : "app"
    }

    private static func tint(_ name: String?) -> Color {
        ["blue": .blue, "pink": .pink, "teal": .teal, "orange": .orange, "purple": .purple, "indigo": .indigo,
         "green": .green, "red": .red, "yellow": .yellow, "cyan": .cyan, "mint": .mint][name ?? ""] ?? .gray
    }

    private var initials: String {
        let source = profile.displayName.isEmpty ? profile.email : profile.displayName
        let letters = source
            .split(whereSeparator: { $0 == " " || $0 == "." || $0 == "@" })
            .prefix(2)
            .compactMap(\.first)
        return String(letters).uppercased()
    }

    private var versionText: String {
        let info = Bundle.main.infoDictionary
        let version = info?["CFBundleShortVersionString"] as? String ?? "?"
        let build = info?["CFBundleVersion"] as? String ?? "?"
        return "TPCloud \(version) (\(build))"
    }
}

/// The `tpcloud` command for a Mac or Linux terminal: the same one-line install as the website's
/// (this app can't put a command in the terminal by itself), so every way ends in one tpcloud.
struct TerminalView: View {
    #if os(macOS)
    /// The command comes inside the app; a sandboxed app can't put it on the PATH itself, so this
    /// one line links it (and `tphome`, the same file under another name).
    static var command: String {
        let helper = Bundle.main.bundleURL.appending(path: "Contents/Helpers/tpcloud").path
        return "sudo mkdir -p /usr/local/bin && sudo ln -sf '\(helper)' /usr/local/bin/tpcloud && sudo ln -sf '\(helper)' /usr/local/bin/tphome"
    }
    static let footer = "The tpcloud command comes with this app and updates with it. Paste this once in Terminal to use it from anywhere (it asks for your password), then: tpcloud login."
    #else
    static let command = "curl -fsSL https://tpcloud.migueltaibo.com/get | sh"
    static let footer = "Paste it in Terminal on a Mac or a Linux computer. It installs the tpcloud command (and, on Linux, the TPCloud app); running it again updates it. Then: tpcloud login."
    #endif
    @State private var copied = false

    var body: some View {
        List {
            Section {
                Text(Self.command)
                    .font(.callout.monospaced())
                    .textSelection(.enabled)
                Button {
                    #if os(macOS)
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(Self.command, forType: .string)
                    #else
                    UIPasteboard.general.string = Self.command
                    #endif
                    copied = true
                } label: {
                    Label(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc")
                }
            } footer: {
                Text(Self.footer)
            }
            Section("What it does") {
                LabeledContent("tpcloud login", value: "sign in")
                LabeledContent("tpcloud", value: "files, shares and sessions, in the terminal")
                LabeledContent("tpcloud users", value: "accounts (admins)")
                LabeledContent("tpcloud host update", value: "update the server")
                LabeledContent("tphome", value: "the house")
                #if os(macOS)
                LabeledContent("Your files", value: "in the Finder, under Locations")
                #else
                LabeledContent("Your files", value: "in Apple's Files app, under Locations")
                #endif
            }
        }
        .navigationTitle("Terminal")
    }
}
