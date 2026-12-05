import FileProvider
import SwiftUI
import TPCore
import UIKit
import UniformTypeIdentifiers

/// iOS Share Extension ("TPCloud Store"): lets any app (Photos, Safari, Files, WhatsApp...)
/// upload photos, videos, files, or links directly to a folder in TPCloud Store, or send a quick
/// note/link straight to Brain's task inbox.
@objc(ShareViewController)
final class ShareViewController: UIViewController {
    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .clear

        let items = (extensionContext?.inputItems as? [NSExtensionItem]) ?? []
        let model = ShareModel(extensionItems: items)
        let root = ShareRootView(model: model) { [weak self] in
            self?.extensionContext?.completeRequest(returningItems: nil)
        } onCancel: { [weak self] in
            self?.extensionContext?.cancelRequest(withError: NSError(domain: NSCocoaErrorDomain, code: NSUserCancelledError))
        }

        let host = UIHostingController(rootView: root)
        host.view.backgroundColor = .clear
        addChild(host)
        view.addSubview(host.view)
        host.view.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            host.view.topAnchor.constraint(equalTo: view.topAnchor),
            host.view.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            host.view.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            host.view.trailingAnchor.constraint(equalTo: view.trailingAnchor),
        ])
        host.didMove(toParent: self)
    }
}

// MARK: - Shared payload extraction & upload model

struct SharedFile: Identifiable, Sendable {
    let id = UUID()
    let url: URL
    let filename: String
    let size: Int
    let mtime: Date?
    let isImage: Bool
    let isVideo: Bool
}

enum ShareDestinationKind: String, CaseIterable {
    case store = "TPCloud Store"
    case brain = "Brain Inbox"
}

@MainActor
final class ShareModel: ObservableObject {
    @Published var files: [SharedFile] = []
    @Published var sharedText: String = ""
    @Published var destinationKind: ShareDestinationKind = .store
    @Published var isPreparing = true
    @Published var isUploading = false
    @Published var uploadFraction: Double = 0
    @Published var uploadStatus: String = ""
    @Published var errorMessage: String?
    @Published var done = false

    @Published var networkName: String = ""
    @Published var rootPath: String = ""
    @Published var selectedPath: String = ""
    @Published var selectedLabel: String = "Home"
    @Published var favorites: [StoreFavorite] = []

    private let extensionItems: [NSExtensionItem]
    private var connection: TPConnection?
    private var networkID: String?
    private let tempDir: URL

    private static let lastFolderPathKey = "tpcloud.share.lastFolderPath"
    private static let lastFolderLabelKey = "tpcloud.share.lastFolderLabel"

    init(extensionItems: [NSExtensionItem]) {
        self.extensionItems = extensionItems
        self.tempDir = FileManager.default.temporaryDirectory
            .appending(path: "tpcloud-share-\(UUID().uuidString)", directoryHint: .isDirectory)
        try? FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
    }

    deinit {
        let dir = tempDir
        try? FileManager.default.removeItem(at: dir)
    }

    var canUseBrain: Bool { !sharedText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    var storeClient: StoreClient? {
        connection.map { StoreClient(client: HTTPClient(.store, connection: $0)) }
    }

    func prepare() async {
        isPreparing = true
        errorMessage = nil

        async let connTask: Void = connectToHost()
        async let extractTask: Void = extractAttachments()
        _ = await (connTask, extractTask)

        if files.isEmpty && canUseBrain {
            destinationKind = .brain
        }
        isPreparing = false
    }

    private func connectToHost() async {
        let networks = SavedNetwork.saved()
        let currentID = TPShared.defaults.string(forKey: "tpcloud.network.current") ?? networks.first?.id
        guard let currentID,
              let network = networks.first(where: { $0.id == currentID }),
              let token = SessionTokenStore().load(for: currentID) else {
            errorMessage = "Open TPCloud and sign in first."
            return
        }
        networkID = currentID
        networkName = network.name

        guard let fallback = network.lastAddress ?? network.addresses.first?.url else {
            errorMessage = "No server address saved for \(network.name)."
            return
        }

        let probe = TPConnection(network: network, address: fallback, token: token)
        let address = await NetworkStore.fastest(network, session: probe.session) ?? fallback
        let conn = address == fallback ? probe : TPConnection(network: network, address: address, token: token)
        connection = conn

        let emailKey = "tpcloud.fileprovider.email.\(currentID)"
        var email = TPShared.defaults.string(forKey: emailKey)
        if email == nil {
            if let profile: UserProfile = try? await HTTPClient(.auth, connection: conn).get("/auth/passkey/me") {
                email = profile.email
                TPShared.defaults.set(profile.email, forKey: emailKey)
            }
        }
        guard let email else {
            errorMessage = "Couldn't reach your TPCloud account."
            return
        }

        let home = "users/\(email)"
        rootPath = home

        if let lastPath = TPShared.defaults.string(forKey: Self.lastFolderPathKey),
           (lastPath == home || lastPath.hasPrefix("\(home)/") || lastPath == "shared" || lastPath.hasPrefix("shared/")) {
            selectedPath = lastPath
            selectedLabel = TPShared.defaults.string(forKey: Self.lastFolderLabelKey) ?? Self.displayName(for: lastPath, root: home)
        } else {
            selectedPath = home
            selectedLabel = "Home"
        }

        if let store = storeClient, let favs = try? await store.favorites() {
            favorites = favs
        }
    }

    func selectFolder(path: String, label: String? = nil) {
        selectedPath = path
        selectedLabel = label ?? Self.displayName(for: path, root: rootPath)
    }

    static func displayName(for path: String, root: String) -> String {
        if path == root { return "Home" }
        if path == "shared" { return "Shared" }
        return (path as NSString).lastPathComponent
    }

    func send() async -> Bool {
        guard let conn = connection else {
            errorMessage = "Not connected to TPCloud."
            return false
        }
        isUploading = true
        errorMessage = nil
        uploadFraction = 0

        do {
            if destinationKind == .brain {
                uploadStatus = "Saving to Brain Inbox…"
                let text = sharedText.trimmingCharacters(in: .whitespacesAndNewlines)
                struct CaptureBody: Encodable { let text: String }
                struct CaptureResp: Decodable { let path: String? }
                let _: CaptureResp = try await HTTPClient(.brain, connection: conn).post("/api/tasks/inbox", body: CaptureBody(text: text))
                uploadFraction = 1
                done = true
                isUploading = false
                return true
            }

            let store = StoreClient(client: HTTPClient(.store, connection: conn))
            // Ensure Downloads exists if chosen as a quick destination.
            if selectedPath == "\(rootPath)/Downloads" {
                try? await store.createFolder(path: selectedPath)
            }

            var toUpload = files
            if toUpload.isEmpty, canUseBrain {
                // Save shared link/text as a file if the user chose TPCloud Store.
                let text = sharedText.trimmingCharacters(in: .whitespacesAndNewlines)
                let formatter = DateFormatter()
                formatter.locale = Locale(identifier: "en_US_POSIX")
                formatter.dateFormat = "yyyy-MM-dd-HHmmss"
                let name = "Shared-\(formatter.string(from: Date())).txt"
                let url = tempDir.appending(path: name)
                try Data(text.utf8).write(to: url)
                toUpload = [SharedFile(url: url, filename: name, size: text.utf8.count, mtime: Date(), isImage: false, isVideo: false)]
            }

            guard !toUpload.isEmpty else {
                errorMessage = "Nothing to upload."
                isUploading = false
                return false
            }

            TPShared.defaults.set(selectedPath, forKey: Self.lastFolderPathKey)
            TPShared.defaults.set(selectedLabel, forKey: Self.lastFolderLabelKey)

            let totalBytes = max(1, toUpload.reduce(0) { $0 + max($1.size, 1) })
            var uploadedBefore = 0

            for (idx, item) in toUpload.enumerated() {
                uploadStatus = toUpload.count == 1
                    ? "Uploading \(item.filename)…"
                    : "Uploading \(idx + 1) of \(toUpload.count)…"
                let fileProgress = Progress(totalUnitCount: Int64(max(item.size, 1)))
                let base = uploadedBefore
                let observation = fileProgress.observe(\.completedUnitCount) { [weak self] progress, _ in
                    let fraction = Double(base + Int(progress.completedUnitCount)) / Double(totalBytes)
                    Task { @MainActor [weak self] in
                        self?.uploadFraction = min(max(fraction, 0), 1)
                    }
                }
                defer { observation.invalidate() }

                try await store.uploadFile(
                    at: item.url,
                    to: selectedPath,
                    filename: item.filename,
                    mtime: item.mtime,
                    chunkSize: 4 * 1024 * 1024,
                    progress: fileProgress
                )
                uploadedBefore += max(item.size, 1)
                uploadFraction = Double(uploadedBefore) / Double(totalBytes)
            }

            // Refresh Apple's Files app immediately so the uploaded files appear right away.
            if let networkID {
                let domains = (try? await NSFileProviderManager.domains()) ?? []
                for domain in domains where domain.identifier.rawValue == networkID {
                    try? await NSFileProviderManager(for: domain)?.signalEnumerator(for: .workingSet)
                }
            }

            done = true
            isUploading = false
            return true
        } catch {
            errorMessage = apiErrorMessage(error)
            isUploading = false
            return false
        }
    }

    // MARK: - Attachment extraction

    private func extractAttachments() async {
        var collectedFiles: [SharedFile] = []
        var texts: [String] = []
        var counter = 0

        for item in extensionItems {
            for provider in item.attachments ?? [] {
                counter += 1
                if provider.hasItemConformingToTypeIdentifier(UTType.movie.identifier) {
                    if let file = await loadFile(from: provider, typeIdentifier: UTType.movie.identifier, fallbackExt: "mov", index: counter, isImage: false, isVideo: true) {
                        collectedFiles.append(file)
                        continue
                    }
                }
                if provider.hasItemConformingToTypeIdentifier(UTType.image.identifier) {
                    if let file = await loadFile(from: provider, typeIdentifier: UTType.image.identifier, fallbackExt: "jpg", index: counter, isImage: true, isVideo: false) {
                        collectedFiles.append(file)
                        continue
                    }
                    if let file = await loadImageFallback(from: provider, index: counter) {
                        collectedFiles.append(file)
                        continue
                    }
                }
                if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                    if let file = await loadFile(from: provider, typeIdentifier: UTType.fileURL.identifier, fallbackExt: "bin", index: counter, isImage: false, isVideo: false) {
                        collectedFiles.append(file)
                        continue
                    }
                }
                if provider.hasItemConformingToTypeIdentifier(UTType.pdf.identifier) {
                    if let file = await loadFile(from: provider, typeIdentifier: UTType.pdf.identifier, fallbackExt: "pdf", index: counter, isImage: false, isVideo: false) {
                        collectedFiles.append(file)
                        continue
                    }
                }
                if provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
                    if let url = await loadURL(from: provider) {
                        if url.isFileURL, let file = copyLocalFile(url, suggestedName: provider.suggestedName, fallbackExt: "bin", index: counter, isImage: false, isVideo: false) {
                            collectedFiles.append(file)
                        } else {
                            texts.append(url.absoluteString)
                        }
                        continue
                    }
                }
                if provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier) {
                    if let str = await loadText(from: provider), !str.isEmpty {
                        texts.append(str)
                        continue
                    }
                }
                if provider.hasItemConformingToTypeIdentifier(UTType.data.identifier) {
                    if let file = await loadFile(from: provider, typeIdentifier: UTType.data.identifier, fallbackExt: "bin", index: counter, isImage: false, isVideo: false) {
                        collectedFiles.append(file)
                    }
                }
            }
        }

        files = collectedFiles
        sharedText = texts.joined(separator: "\n")
    }

    private func loadFile(from provider: NSItemProvider, typeIdentifier: String, fallbackExt: String, index: Int, isImage: Bool, isVideo: Bool) async -> SharedFile? {
        let suggested = provider.suggestedName
        let dir = tempDir
        return await withCheckedContinuation { continuation in
            provider.loadFileRepresentation(forTypeIdentifier: typeIdentifier) { url, _ in
                guard let url else {
                    continuation.resume(returning: nil)
                    return
                }
                let copied = Self.copyInto(dir, from: url, suggestedName: suggested, fallbackExt: fallbackExt, index: index, isImage: isImage, isVideo: isVideo)
                continuation.resume(returning: copied)
            }
        }
    }

    private func loadImageFallback(from provider: NSItemProvider, index: Int) async -> SharedFile? {
        let suggested = provider.suggestedName
        let dir = tempDir
        return await withCheckedContinuation { continuation in
            provider.loadObject(ofClass: UIImage.self) { object, _ in
                guard let image = object as? UIImage, let data = image.jpegData(compressionQuality: 0.92) else {
                    continuation.resume(returning: nil)
                    return
                }
                let base = (suggested?.isEmpty == false ? suggested! : "Photo-\(index)")
                let filename = base.lowercased().hasSuffix(".jpg") || base.lowercased().hasSuffix(".jpeg") ? base : "\(base).jpg"
                let dest = dir.appending(path: "\(UUID().uuidString)-\(filename)")
                do {
                    try data.write(to: dest)
                    continuation.resume(returning: SharedFile(url: dest, filename: filename, size: data.count, mtime: Date(), isImage: true, isVideo: false))
                } catch {
                    continuation.resume(returning: nil)
                }
            }
        }
    }

    private func loadURL(from provider: NSItemProvider) async -> URL? {
        await withCheckedContinuation { continuation in
            _ = provider.loadObject(ofClass: URL.self) { url, _ in
                continuation.resume(returning: url)
            }
        }
    }

    private func loadText(from provider: NSItemProvider) async -> String? {
        await withCheckedContinuation { continuation in
            _ = provider.loadObject(ofClass: String.self) { str, _ in
                continuation.resume(returning: str)
            }
        }
    }

    private func copyLocalFile(_ url: URL, suggestedName: String?, fallbackExt: String, index: Int, isImage: Bool, isVideo: Bool) -> SharedFile? {
        let accessed = url.startAccessingSecurityScopedResource()
        defer { if accessed { url.stopAccessingSecurityScopedResource() } }
        return Self.copyInto(tempDir, from: url, suggestedName: suggestedName, fallbackExt: fallbackExt, index: index, isImage: isImage, isVideo: isVideo)
    }

    private nonisolated static func copyInto(
        _ dir: URL,
        from source: URL,
        suggestedName: String?,
        fallbackExt: String,
        index: Int,
        isImage: Bool,
        isVideo: Bool
    ) -> SharedFile? {
        let rawName = source.lastPathComponent
        let ext = source.pathExtension.isEmpty ? fallbackExt : source.pathExtension
        let filename: String
        if !rawName.isEmpty, rawName != "/" {
            filename = rawName
        } else if let suggestedName, !suggestedName.isEmpty {
            filename = (suggestedName as NSString).pathExtension.isEmpty ? "\(suggestedName).\(ext)" : suggestedName
        } else {
            filename = "Item-\(index).\(ext)"
        }
        let dest = dir.appending(path: "\(UUID().uuidString)-\(filename)")
        do {
            try FileManager.default.copyItem(at: source, to: dest)
            let values = try? dest.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey])
            let uti = UTType(filenameExtension: dest.pathExtension)
            return SharedFile(
                url: dest,
                filename: filename,
                size: values?.fileSize ?? 0,
                mtime: values?.contentModificationDate,
                isImage: isImage || (uti?.conforms(to: .image) ?? false),
                isVideo: isVideo || (uti?.conforms(to: .movie) ?? false)
            )
        } catch {
            return nil
        }
    }
}

// MARK: - SwiftUI Share UI

private struct ShareRootView: View {
    @StateObject var model: ShareModel
    let onDone: () -> Void
    let onCancel: () -> Void

    @State private var showFolderBrowser = false

    var body: some View {
        NavigationStack {
            List {
                summarySection

                if model.canUseBrain {
                    Section {
                        Picker("Destination", selection: $model.destinationKind) {
                            ForEach(ShareDestinationKind.allCases, id: \.self) { kind in
                                Text(kind.rawValue).tag(kind)
                            }
                        }
                        .pickerStyle(.segmented)
                    }
                }

                if model.destinationKind == .store {
                    storeDestinationSection
                } else {
                    Section("Brain Inbox") {
                        TextEditor(text: $model.sharedText)
                            .frame(minHeight: 90)
                    }
                }

                if model.isUploading {
                    Section {
                        VStack(alignment: .leading, spacing: 8) {
                            ProgressView(value: model.uploadFraction)
                            Text(model.uploadStatus)
                                .font(.footnote)
                                .foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 4)
                    }
                }

                if let error = model.errorMessage {
                    Section {
                        Label(error, systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(.red)
                            .font(.footnote)
                    }
                }
            }
            .navigationTitle("TPCloud Store")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel", action: onCancel)
                        .disabled(model.isUploading)
                }
                ToolbarItem(placement: .confirmationAction) {
                    if model.done {
                        Image(systemName: "checkmark.circle.fill")
                            .foregroundStyle(.green)
                    } else {
                        Button(model.destinationKind == .brain ? "Save" : "Upload") {
                            Task {
                                if await model.send() {
                                    try? await Task.sleep(for: .milliseconds(450))
                                    onDone()
                                }
                            }
                        }
                        .fontWeight(.semibold)
                        .disabled(model.isPreparing || model.isUploading || (model.files.isEmpty && !model.canUseBrain) || model.rootPath.isEmpty)
                    }
                }
            }
            .navigationDestination(isPresented: $showFolderBrowser) {
                if let store = model.storeClient {
                    ShareFolderPicker(
                        store: store,
                        rootPath: model.rootPath,
                        currentPath: model.selectedPath.isEmpty ? model.rootPath : model.selectedPath
                    ) { path, label in
                        model.selectFolder(path: path, label: label)
                        showFolderBrowser = false
                    }
                }
            }
        }
        .task { await model.prepare() }
    }

    @ViewBuilder
    private var summarySection: some View {
        Section {
            if model.isPreparing {
                HStack(spacing: 12) {
                    ProgressView()
                    Text("Preparing items…")
                        .foregroundStyle(.secondary)
                }
            } else if !model.files.isEmpty {
                let totalSize = model.files.reduce(0) { $0 + $1.size }
                HStack(spacing: 12) {
                    Image(systemName: summaryIcon)
                        .font(.title2)
                        .foregroundStyle(.tint)
                        .frame(width: 36, height: 36)
                        .background(.tint.opacity(0.12), in: .rect(cornerRadius: 10))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(model.files.count == 1 ? model.files[0].filename : "\(model.files.count) items")
                            .font(.headline)
                            .lineLimit(1)
                        Text(ByteCountFormatter.string(fromByteCount: Int64(totalSize), countStyle: .file))
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 2)
            } else if model.canUseBrain {
                VStack(alignment: .leading, spacing: 4) {
                    Text(model.sharedText)
                        .lineLimit(3)
                        .font(.subheadline)
                }
            } else {
                Text("No supported items found.")
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var summaryIcon: String {
        if model.files.allSatisfy(\.isImage) { return "photo.on.rectangle" }
        if model.files.allSatisfy(\.isVideo) { return "video" }
        return "doc.on.doc"
    }

    @ViewBuilder
    private var storeDestinationSection: some View {
        Section("Save to") {
            Button {
                showFolderBrowser = true
            } label: {
                HStack {
                    Label(model.selectedLabel, systemImage: "folder.fill")
                        .foregroundStyle(.primary)
                    Spacer()
                    Text("Browse")
                        .font(.subheadline)
                        .foregroundStyle(.tint)
                    Image(systemName: "chevron.right")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(.tertiary)
                }
            }
            .disabled(model.storeClient == nil)

            if !model.rootPath.isEmpty {
                quickRow("Home", path: model.rootPath, symbol: "house")
                quickRow("Downloads", path: "\(model.rootPath)/Downloads", symbol: "arrow.down.circle")
                quickRow("Shared", path: "shared", symbol: "person.2")
            }
        }

        if !model.favorites.isEmpty {
            Section("Favorites") {
                ForEach(model.favorites) { fav in
                    quickRow(fav.label, path: fav.path, symbol: "star.fill")
                }
            }
        }
    }

    private func quickRow(_ label: String, path: String, symbol: String) -> some View {
        Button {
            model.selectFolder(path: path, label: label)
        } label: {
            HStack {
                Label(label, systemImage: symbol)
                    .foregroundStyle(.primary)
                Spacer()
                if model.selectedPath == path {
                    Image(systemName: "checkmark")
                        .foregroundStyle(.tint)
                        .fontWeight(.semibold)
                }
            }
        }
    }
}

/// Lightweight folder browser for the Share Extension.
private struct ShareFolderPicker: View {
    let store: StoreClient
    let rootPath: String
    @State var currentPath: String
    let onPick: (String, String) -> Void

    @State private var folders: [FileEntry] = []
    @State private var isLoading = true
    @State private var error: String?
    @State private var showNewFolder = false
    @State private var newFolderName = ""

    private var currentTitle: String {
        ShareModel.displayName(for: currentPath, root: rootPath)
    }

    private var canGoUp: Bool {
        currentPath != rootPath && currentPath != "shared" && currentPath.contains("/")
    }

    var body: some View {
        List {
            if canGoUp {
                Button {
                    let parent = (currentPath as NSString).deletingLastPathComponent
                    currentPath = parent
                } label: {
                    Label("Parent Folder", systemImage: "arrow.turn.left.up")
                }
            }

            if isLoading {
                ProgressView()
                    .frame(maxWidth: .infinity)
            } else if let error {
                Text(error).foregroundStyle(.red).font(.footnote)
            } else if folders.isEmpty {
                Text("No subfolders")
                    .foregroundStyle(.secondary)
            } else {
                ForEach(folders) { entry in
                    Button {
                        currentPath = "\(currentPath)/\(entry.name)"
                    } label: {
                        HStack {
                            Label(entry.name, systemImage: "folder.fill")
                                .foregroundStyle(.primary)
                            Spacer()
                            Image(systemName: "chevron.right")
                                .font(.footnote.weight(.semibold))
                                .foregroundStyle(.tertiary)
                        }
                    }
                }
            }
        }
        .navigationTitle(currentTitle)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    showNewFolder = true
                } label: {
                    Image(systemName: "folder.badge.plus")
                }
            }
            ToolbarItem(placement: .bottomBar) {
                Button {
                    onPick(currentPath, currentTitle)
                } label: {
                    Text("Save in “\(currentTitle)”")
                        .fontWeight(.semibold)
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
            }
        }
        .alert("New Folder", isPresented: $showNewFolder) {
            TextField("Folder name", text: $newFolderName)
            Button("Cancel", role: .cancel) { newFolderName = "" }
            Button("Create") {
                let name = newFolderName.trimmingCharacters(in: .whitespacesAndNewlines)
                newFolderName = ""
                guard !name.isEmpty else { return }
                Task {
                    try? await store.createFolder(path: "\(currentPath)/\(name)")
                    await load()
                }
            }
        }
        .task(id: currentPath) { await load() }
    }

    private func load() async {
        isLoading = true
        error = nil
        do {
            let listing = try await store.listDirectory(path: currentPath)
            folders = listing.entries
                .filter { $0.isDirectory }
                .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        } catch {
            self.error = apiErrorMessage(error)
        }
        isLoading = false
    }
}
