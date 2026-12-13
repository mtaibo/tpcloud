import SwiftUI
import TPCloudFeature
import TPCore

private enum MoreDestination: Hashable {
    case brain
    #if os(iOS)
    case filesBridge
    case health
    #endif
    case account
    case networks
    case server
    case terminal
}

/// The fourth tab: Brain preview, Files & iCloud integration (iOS), Account, Server, Terminal,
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

    @State private var path: [MoreDestination] = []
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
                    NavigationLink(value: MoreDestination.brain) {
                        Label {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Brain")
                                    .font(.body.weight(.medium))
                                Text("Notes, tasks & AI inbox")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        } icon: {
                            Image(systemName: "brain.head.profile")
                                .foregroundStyle(.purple)
                        }
                    }

                    #if os(iOS)
                    NavigationLink(value: MoreDestination.filesBridge) {
                        Label {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Files & Sync")
                                    .font(.body.weight(.medium))
                                Text("Apple Files, Downloads & iCloud Drive")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        } icon: {
                            Image(systemName: "externaldrive.badge.icloud")
                                .foregroundStyle(.blue)
                        }
                    }

                    NavigationLink(value: MoreDestination.health) {
                        Label {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Health")
                                    .font(.body.weight(.medium))
                                Text("Weight, workouts, sleep & activity to Brain")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        } icon: {
                            Image(systemName: "heart.fill")
                                .foregroundStyle(.pink)
                        }
                    }
                    #endif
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
            path = []
        }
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
