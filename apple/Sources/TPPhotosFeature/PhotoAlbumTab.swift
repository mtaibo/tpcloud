import SwiftUI
import TPCore

/// The name prompts and the delete confirmation behind `AlbumActions`, for screens that aren't
/// inside `PhotoGalleryView` (which has its own): the Mac sidebar's albums.
@MainActor
final class AlbumPrompter: ObservableObject {
    @Published var prompt: PhotoGalleryView.AlbumPrompt?
    @Published var name = ""
    @Published var toDelete: PhotoAlbum?

    var actions: AlbumActions {
        AlbumActions(
            create: { [weak self] ids in
                self?.name = ""
                self?.prompt = .create(ids)
            },
            rename: { [weak self] album in
                self?.name = album.name
                self?.prompt = .rename(album)
            },
            delete: { [weak self] album in self?.toDelete = album }
        )
    }
}

private struct AlbumPromptHost: ViewModifier {
    @ObservedObject var prompter: AlbumPrompter
    let albums: PhotoAlbumsStore

    func body(content: Content) -> some View {
        content
            .alert(prompter.prompt?.title ?? "", isPresented: Binding(get: { prompter.prompt != nil }, set: { if !$0 { prompter.prompt = nil } })) {
                TextField("Name", text: $prompter.name)
                Button("Cancel", role: .cancel) {}
                Button(prompter.prompt?.confirm ?? "Save") { submit() }
                    .disabled(prompter.name.trimmingCharacters(in: .whitespaces).isEmpty)
            }
            .confirmationDialog(
                "Delete “\(prompter.toDelete?.displayName ?? "")”?",
                isPresented: Binding(get: { prompter.toDelete != nil }, set: { if !$0 { prompter.toDelete = nil } }),
                titleVisibility: .visible
            ) {
                Button("Delete Album", role: .destructive) {
                    guard let album = prompter.toDelete else { return }
                    Task { await albums.delete(album) }
                }
            } message: {
                Text("The photos stay in your library. If the album was keeping them out of it, they come back.")
            }
    }

    private func submit() {
        let name = prompter.name.trimmingCharacters(in: .whitespaces)
        guard let prompt = prompter.prompt, !name.isEmpty else { return }
        prompter.prompt = nil
        switch prompt {
        case .create(let ids): Task { await albums.create(name: name, photoIDs: ids) }
        case .rename(let album): Task { await albums.rename(album, to: name) }
        }
    }
}

/// An album (or Shared, Camera, Screenshots) as a place of its own, for the Mac's sidebar, where
/// albums sit under the library like in Photos instead of behind the ••• menu.
public struct PhotoAlbumTab: View {
    let filter: PhotosClient.Filter
    let title: String
    let client: PhotosClient
    @ObservedObject var albums: PhotoAlbumsStore
    @StateObject private var prompter = AlbumPrompter()

    public init(filter: PhotosClient.Filter, title: String, client: PhotosClient, albums: PhotoAlbumsStore) {
        self.filter = filter
        self.title = title
        self.client = client
        self.albums = albums
    }

    public var body: some View {
        NavigationStack {
            PhotoListScreen(filter: filter, fallbackTitle: title, client: client, albums: albums, albumActions: prompter.actions)
        }
        .modifier(AlbumPromptHost(prompter: prompter, albums: albums))
        // Each place its own grid: switching albums in the sidebar shows the new one at once.
        .id(filter)
    }
}
