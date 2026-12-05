#if os(iOS)
import Foundation
import SwiftUI
import TPCore
import UIKit
import UniformTypeIdentifiers

/// A folder on this iPhone (typically inside iCloud Drive, e.g. iCloud Downloads or Documents)
/// linked via a security-scoped bookmark so TPCloud can import or sync its files into Store.
struct LinkedLocalFolder: Codable, Identifiable, Equatable {
    var id: UUID = UUID()
    var name: String
    var bookmark: Data
    /// Relative destination inside `users/<email>/` (e.g. "Downloads" or "iCloud/Documents").
    var destinationSubpath: String
    /// When true, removes the source file after a verified upload to TPCloud Store.
    var moveFiles: Bool = false
    var lastSyncedAt: Date?
    var lastUploadedCount: Int = 0
}

private struct SyncedStamp: Codable, Equatable {
    var size: Int
    var modified: Double
}

@MainActor
final class ICloudFolderSyncStore: ObservableObject {
    @Published var folders: [LinkedLocalFolder] = []
    @Published var autoSyncOnOpen: Bool {
        didSet { UserDefaults.standard.set(autoSyncOnOpen, forKey: Self.autoSyncKey) }
    }
    @Published var isSyncing = false
    @Published var syncProgressText: String?
    @Published var lastError: String?

    private static let foldersKey = "tpcloud.icloud.linkedFolders"
    private static let autoSyncKey = "tpcloud.icloud.autoSyncOnOpen"
    private static let ledgerKey = "tpcloud.icloud.syncLedger"

    private var ledger: [String: SyncedStamp] = [:]

    init() {
        autoSyncOnOpen = UserDefaults.standard.object(forKey: Self.autoSyncKey) as? Bool ?? true
        if let data = UserDefaults.standard.data(forKey: Self.foldersKey),
           let decoded = try? JSONDecoder().decode([LinkedLocalFolder].self, from: data) {
            folders = decoded
        }
        if let data = UserDefaults.standard.data(forKey: Self.ledgerKey),
           let decoded = try? JSONDecoder().decode([String: SyncedStamp].self, from: data) {
            ledger = decoded
        }
    }

    func link(url: URL) {
        let accessed = url.startAccessingSecurityScopedResource()
        defer { if accessed { url.stopAccessingSecurityScopedResource() } }
        do {
            let bookmark = try url.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil)
            let name = url.lastPathComponent.isEmpty ? "Folder" : url.lastPathComponent
            // Unify Downloads automatically when linking iCloud's Downloads folder.
            let defaultDest = name.lowercased() == "downloads" ? "Downloads" : "iCloud/\(name)"
            let folder = LinkedLocalFolder(name: name, bookmark: bookmark, destinationSubpath: defaultDest)
            folders.append(folder)
            persist()
            lastError = nil
        } catch {
            lastError = "Couldn't link folder: \(error.localizedDescription)"
        }
    }

    func remove(at offsets: IndexSet) {
        folders.remove(atOffsets: offsets)
        persist()
    }

    func update(_ folder: LinkedLocalFolder) {
        guard let idx = folders.firstIndex(where: { $0.id == folder.id }) else { return }
        folders[idx] = folder
        persist()
    }

    func syncAll(storeClient: StoreClient, rootPath: String) async {
        guard !isSyncing, !folders.isEmpty else { return }
        isSyncing = true
        lastError = nil
        defer {
            isSyncing = false
            syncProgressText = nil
        }

        var uploadedAny = false
        for idx in folders.indices {
            var folder = folders[idx]
            syncProgressText = "Checking \(folder.name)…"
            do {
                let count = try await syncFolder(&folder, storeClient: storeClient, rootPath: rootPath)
                folder.lastSyncedAt = Date()
                folder.lastUploadedCount = count
                folders[idx] = folder
                if count > 0 { uploadedAny = true }
            } catch {
                lastError = "\(folder.name): \(apiErrorMessage(error))"
            }
        }
        persist()
        if uploadedAny {
            FinderLocations.refresh()
        }
    }

    private func syncFolder(_ folder: inout LinkedLocalFolder, storeClient: StoreClient, rootPath: String) async throws -> Int {
        var stale = false
        let baseURL = try URL(resolvingBookmarkData: folder.bookmark, options: [], relativeTo: nil, bookmarkDataIsStale: &stale)
        let accessed = baseURL.startAccessingSecurityScopedResource()
        defer { if accessed { baseURL.stopAccessingSecurityScopedResource() } }

        if stale, let fresh = try? baseURL.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil) {
            folder.bookmark = fresh
        }

        let cleanDest = folder.destinationSubpath.trimmingCharacters(in: CharacterSet(charactersIn: "/ "))
        let destRoot = cleanDest.isEmpty ? rootPath : "\(rootPath)/\(cleanDest)"
        try await ensurePathExists(destRoot, rootPath: rootPath, storeClient: storeClient)

        let fm = FileManager.default
        guard let enumerator = fm.enumerator(
            at: baseURL,
            includingPropertiesForKeys: [.isRegularFileKey, .isDirectoryKey, .fileSizeKey, .contentModificationDateKey],
            options: [.skipsHiddenFiles]
        ) else { return 0 }

        var createdDirs: Set<String> = [destRoot]
        var uploaded = 0
        let basePath = baseURL.standardizedFileURL.path

        while let item = enumerator.nextObject() as? URL {
            let values = try? item.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey, .contentModificationDateKey])
            guard values?.isRegularFile == true else { continue }
            let full = item.standardizedFileURL.path
            guard full.hasPrefix(basePath) else { continue }
            let rel = String(full.dropFirst(basePath.count)).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
            guard !rel.isEmpty else { continue }

            let size = values?.fileSize ?? 0
            let modified = values?.contentModificationDate?.timeIntervalSince1970 ?? 0
            let stamp = SyncedStamp(size: size, modified: modified)
            let key = "\(folder.id.uuidString)::\(rel)"
            if !folder.moveFiles && ledger[key] == stamp { continue }

            let relDir = (rel as NSString).deletingLastPathComponent
            let filename = (rel as NSString).lastPathComponent
            let targetDir = relDir.isEmpty || relDir == "." ? destRoot : "\(destRoot)/\(relDir)"
            if !createdDirs.contains(targetDir) {
                try await ensurePathExists(targetDir, rootPath: rootPath, storeClient: storeClient)
                createdDirs.insert(targetDir)
            }

            syncProgressText = "Uploading \(filename)…"
            try await storeClient.uploadFile(
                at: item,
                to: targetDir,
                filename: filename,
                mtime: values?.contentModificationDate
            )
            uploaded += 1
            if folder.moveFiles {
                try? fm.removeItem(at: item)
                ledger.removeValue(forKey: key)
            } else {
                ledger[key] = stamp
            }
        }
        return uploaded
    }

    private func ensurePathExists(_ path: String, rootPath: String, storeClient: StoreClient) async throws {
        guard path.hasPrefix(rootPath) else { return }
        let rest = String(path.dropFirst(rootPath.count)).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard !rest.isEmpty else { return }
        var current = rootPath
        for part in rest.split(separator: "/") {
            current += "/\(part)"
            try? await storeClient.createFolder(path: current)
        }
    }

    private func persist() {
        if let data = try? JSONEncoder().encode(folders) {
            UserDefaults.standard.set(data, forKey: Self.foldersKey)
        }
        if let data = try? JSONEncoder().encode(ledger) {
            UserDefaults.standard.set(data, forKey: Self.ledgerKey)
        }
    }
}

/// Manages Apple Files integration ("TPCloud Store" in Locations), unified Safari Downloads,
/// and linked iCloud Drive folders that automatically sync into TPCloud Store.
struct FilesBridgeView: View {
    let storeClient: StoreClient
    let rootPath: String
    @ObservedObject var icloudSync: ICloudFolderSyncStore

    @State private var filesEnabled = true
    @State private var showFolderPicker = false
    @State private var downloadsReady = false
    @State private var downloadsBusy = false
    @State private var statusBanner: String?

    var body: some View {
        List {
            Section {
                HStack(spacing: 12) {
                    Image(systemName: filesEnabled ? "checkmark.circle.fill" : "exclamationmark.circle.fill")
                        .font(.title2)
                        .foregroundStyle(filesEnabled ? .green : .orange)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("TPCloud Store in Files")
                            .font(.headline)
                        Text(filesEnabled
                             ? "Active under Locations in Apple's Files app."
                             : "Enable it in Files → Browse → ••• → Edit.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 2)

                Button {
                    FinderLocations.openSettings()
                } label: {
                    Label("Open Files App", systemImage: "folder")
                }

                Button {
                    FinderLocations.refresh()
                    statusBanner = "Requested Files refresh."
                } label: {
                    Label("Refresh Files Location", systemImage: "arrow.clockwise")
                }
            } header: {
                Text("Apple Files")
            } footer: {
                Text("TPCloud Store works like iCloud Drive across iOS: open, edit, move, and save from any app, or use Share → TPCloud Store.")
            }

            Section {
                Button {
                    Task { await setupUnifiedDownloads() }
                } label: {
                    HStack {
                        Label(downloadsReady ? "Downloads Folder Ready" : "Create & Favorite Downloads Folder", systemImage: "arrow.down.circle")
                        Spacer()
                        if downloadsBusy {
                            ProgressView()
                        } else if downloadsReady {
                            Image(systemName: "checkmark").foregroundStyle(.green)
                        }
                    }
                }
                .disabled(downloadsBusy)

                Button {
                    if let url = URL(string: UIApplication.openSettingsURLString) {
                        UIApplication.shared.open(url)
                    }
                } label: {
                    Label("Open iPhone Settings", systemImage: "gear")
                }
            } header: {
                Text("Unified Downloads")
            } footer: {
                Text("To save every Safari download straight to TPCloud Store (synced with your Mac and server), go to Settings → Apps → Safari → Downloads → Other… and pick TPCloud Store → Downloads.")
            }

            Section {
                Toggle("Sync linked folders on open", isOn: $icloudSync.autoSyncOnOpen)

                ForEach(icloudSync.folders) { folder in
                    NavigationLink {
                        LinkedFolderDetailView(folder: folder) { updated in
                            icloudSync.update(updated)
                        }
                    } label: {
                        VStack(alignment: .leading, spacing: 3) {
                            HStack {
                                Label(folder.name, systemImage: "icloud.and.arrow.up")
                                    .font(.body.weight(.medium))
                                Spacer()
                                if folder.moveFiles {
                                    Text("Move")
                                        .font(.caption2.weight(.semibold))
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 2)
                                        .background(.orange.opacity(0.16), in: .capsule)
                                        .foregroundStyle(.orange)
                                }
                            }
                            Text("→ TPCloud Store/\(folder.destinationSubpath)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            if let date = folder.lastSyncedAt {
                                Text("Synced \(date.formatted(.relative(presentation: .named))) · \(folder.lastUploadedCount) uploaded")
                                    .font(.caption2)
                                    .foregroundStyle(.tertiary)
                            }
                        }
                        .padding(.vertical, 2)
                    }
                }
                .onDelete { icloudSync.remove(at: $0) }

                Button {
                    showFolderPicker = true
                } label: {
                    Label("Link Folder from iCloud Drive…", systemImage: "folder.badge.plus")
                }

                if !icloudSync.folders.isEmpty {
                    Button {
                        Task { await icloudSync.syncAll(storeClient: storeClient, rootPath: rootPath) }
                    } label: {
                        HStack {
                            Label(icloudSync.syncProgressText ?? "Sync Linked Folders Now", systemImage: "arrow.triangle.2.circlepath")
                            Spacer()
                            if icloudSync.isSyncing { ProgressView() }
                        }
                    }
                    .disabled(icloudSync.isSyncing)
                }

                if let error = icloudSync.lastError {
                    Text(error)
                        .font(.footnote)
                        .foregroundStyle(.red)
                }
            } header: {
                Text("iCloud Drive Folders")
            } footer: {
                Text("Pick any folder from iCloud Drive (such as iCloud Downloads or Documents) to copy or move its files into TPCloud Store automatically.")
            }

            if let statusBanner {
                Section {
                    Text(statusBanner)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .navigationTitle("Files & Sync")
        .navigationBarTitleDisplayMode(.inline)
        .fileImporter(isPresented: $showFolderPicker, allowedContentTypes: [.folder]) { result in
            if case .success(let url) = result {
                icloudSync.link(url: url)
            }
        }
        .task {
            filesEnabled = await FinderLocations.isEnabled()
        }
    }

    private func setupUnifiedDownloads() async {
        downloadsBusy = true
        defer { downloadsBusy = false }
        let path = "\(rootPath)/Downloads"
        try? await storeClient.createFolder(path: path)
        _ = try? await storeClient.addFavorites([(location: .external, path: path)])
        FinderLocations.refresh()
        downloadsReady = true
        statusBanner = "Downloads folder created and added to Favorites."
    }
}

private struct LinkedFolderDetailView: View {
    @State var folder: LinkedLocalFolder
    let onSave: (LinkedLocalFolder) -> Void

    var body: some View {
        Form {
            Section("Destination in TPCloud Store") {
                TextField("e.g. Downloads or iCloud/Documents", text: $folder.destinationSubpath)
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
            }
            Section {
                Toggle("Move files (delete from iCloud after upload)", isOn: $folder.moveFiles)
            } footer: {
                Text("When off, files are copied to TPCloud Store and kept in iCloud Drive.")
            }
        }
        .navigationTitle(folder.name)
        .navigationBarTitleDisplayMode(.inline)
        .onChange(of: folder) { _, updated in
            onSave(updated)
        }
    }
}
#endif
