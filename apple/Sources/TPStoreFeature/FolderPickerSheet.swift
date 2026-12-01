import SwiftUI
import TPCore

/// Picks the folder to move or copy an item into, browsing from where it is, like the web's
/// Move to… / Copy to…: up to Home (or Shared) and down into any folder.
struct FolderPickerSheet: View {
    enum Mode { case move, copy }

    let mode: Mode
    let entry: FileEntry
    let from: StoreFolder
    let storeClient: StoreClient
    let onDone: (String?) -> Void

    @State private var path: String
    @State private var folders: [FileEntry] = []
    @State private var isLoading = false
    @State private var error: String?
    @State private var isWorking = false

    init(mode: Mode, entry: FileEntry, from: StoreFolder, storeClient: StoreClient, onDone: @escaping (String?) -> Void) {
        self.mode = mode
        self.entry = entry
        self.from = from
        self.storeClient = storeClient
        self.onDone = onDone
        _path = State(initialValue: from.path)
    }

    private var verb: String { mode == .move ? "Move" : "Copy" }

    /// Home is `users/<email>`, Shared is `shared`: nothing above them is the person's.
    private var canGoUp: Bool {
        let parts = path.split(separator: "/")
        return parts.count > (path.hasPrefix("users/") ? 2 : 1)
    }

    private var title: String {
        if path.hasPrefix("users/") && path.split(separator: "/").count == 2 { return "Home" }
        if path == StoreFolder.sharedPath { return "Shared" }
        return path.split(separator: "/").last.map(String.init) ?? "Home"
    }

    /// The item itself (a folder can't go inside itself) and where it already is.
    private func isOff(_ folder: FileEntry) -> Bool {
        "\(path)/\(folder.name)" == from.entryPath(entry.name)
    }

    var body: some View {
        NavigationStack {
            List {
                if canGoUp {
                    Button {
                        path = path.split(separator: "/").dropLast().joined(separator: "/")
                    } label: {
                        Label("Up", systemImage: "arrow.up")
                    }
                }
                ForEach(folders) { folder in
                    Button {
                        path = "\(path)/\(folder.name)"
                    } label: {
                        Label(folder.name, systemImage: "folder.fill")
                    }
                    .disabled(isOff(folder))
                }
                if !isLoading && folders.isEmpty {
                    Text("No folders here").foregroundStyle(.secondary)
                }
            }
            .overlay { if isLoading { ProgressView() } }
            .navigationTitle(title)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel", systemImage: "xmark") { onDone(nil) }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("\(verb) Here", systemImage: "checkmark") { Task { await confirm() } }
                        .disabled(isWorking || (mode == .move && path == from.path))
                }
            }
            .safeAreaInset(edge: .bottom) {
                if let error {
                    Label(error, systemImage: "exclamationmark.circle.fill")
                        .font(.footnote).foregroundStyle(.red).padding()
                }
            }
            .task(id: path) { await load() }
        }
        #if os(macOS)
        .frame(minWidth: 420, minHeight: 460)
        #endif
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            let listing = try await storeClient.listDirectory(path: path, location: from.location)
            folders = listing.entries.filter(\.isDirectory).sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
            error = nil
        } catch {
            folders = []
            self.error = apiErrorMessage(error)
        }
    }

    private func confirm() async {
        isWorking = true
        defer { isWorking = false }
        do {
            let source = from.entryPath(entry.name)
            switch mode {
            case .move: try await storeClient.move(path: source, destDir: path, location: from.location)
            case .copy: try await storeClient.copy(path: source, destDir: path, location: from.location)
            }
            onDone(path)
        } catch {
            self.error = apiErrorMessage(error)
        }
    }
}
