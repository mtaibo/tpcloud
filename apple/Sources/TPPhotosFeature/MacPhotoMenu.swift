#if os(macOS)
import AppKit
import Photos
import TPCore

/// What a right click on a photo offers on the Mac, the same as the web's menu and more: open,
/// favourite, albums, copy (to paste into a chat or a mail), share, export the original, add it
/// to the Mac's Photos library, delete.
@MainActor
struct MacPhotoMenu {
    let client: PhotosClient
    var albums: PhotoAlbumsStore?
    /// The album on screen, for «Remove from …».
    var currentAlbum: PhotoAlbum?
    var onOpen: (Photo) -> Void = { _ in }
    var onRemovedFromAlbum: ((Photo) -> Void)?
    /// Asks for a name and makes an album with these photos.
    var onNewAlbum: (([Int]) -> Void)?

    func make(for photo: Photo, in view: NSView, at point: CGPoint, delete: @escaping () -> Void) -> NSMenu {
        let menu = NSMenu()
        menu.addItem(MenuAction("Open", "arrow.up.left.and.arrow.down.right") { onOpen(photo) })
        menu.addItem(.separator())

        if let albums {
            if albums.favoritesAlbum != nil {
                let on = albums.isFavorite(photo.id)
                menu.addItem(MenuAction(on ? "Remove from Favorites" : "Add to Favorites", on ? "heart.slash" : "heart") {
                    Task { await albums.setFavorite(photo.id, !on) }
                })
            }
            let addTo = NSMenuItem(title: "Add to Album", action: nil, keyEquivalent: "")
            addTo.image = NSImage(systemSymbolName: "rectangle.stack.badge.plus", accessibilityDescription: nil)
            let submenu = NSMenu()
            for album in albums.albums where !album.isFavorites && album.id != currentAlbum?.id {
                submenu.addItem(MenuAction(album.displayName, album.hidden ? "eye.slash" : "rectangle.stack") {
                    Task { await albums.add([photo.id], to: album) }
                })
            }
            if !submenu.items.isEmpty { submenu.addItem(.separator()) }
            if let onNewAlbum {
                submenu.addItem(MenuAction("New Album…", "plus") { onNewAlbum([photo.id]) })
            }
            addTo.submenu = submenu
            menu.addItem(addTo)
            if let current = currentAlbum, !current.isFavorites {
                menu.addItem(MenuAction("Remove from “\(current.displayName)”", "rectangle.stack.badge.minus") {
                    onRemovedFromAlbum?(photo)
                    Task { await albums.remove([photo.id], from: current) }
                })
            }
            menu.addItem(.separator())
        }

        menu.addItem(MenuAction("Copy", "doc.on.doc") { copy(photo) })
        menu.addItem(MenuAction("Share…", "square.and.arrow.up") { [weak view] in
            guard let view else { return }
            share(photo, from: view, at: point)
        })
        menu.addItem(MenuAction("Export Original…", "arrow.down.circle") { [weak view] in export(photo, window: view?.window) })
        menu.addItem(MenuAction("Add to Photos Library", "photo.badge.plus") { addToPhotosLibrary(photo) })
        menu.addItem(.separator())
        menu.addItem(MenuAction("Delete…", "trash", action: delete))
        return menu
    }

    // MARK: - Actions

    /// The original as a file (pastes into the Finder) and, for a photo, as a picture too
    /// (pastes into a chat with an AI, a mail, a document).
    private func copy(_ photo: Photo) {
        Task {
            guard let url = await PhotoShareDownloads.original(of: photo, client: client) else { return failed("copy") }
            var items: [NSPasteboardWriting] = [url as NSURL]
            if !photo.isVideo, let image = NSImage(contentsOf: url) { items.insert(image, at: 0) }
            NSPasteboard.general.clearContents()
            NSPasteboard.general.writeObjects(items)
        }
    }

    private func share(_ photo: Photo, from view: NSView, at point: CGPoint) {
        Task {
            guard let url = await PhotoShareDownloads.original(of: photo, client: client) else { return failed("share") }
            let picker = NSSharingServicePicker(items: [url])
            picker.show(relativeTo: CGRect(origin: point, size: CGSize(width: 1, height: 1)), of: view, preferredEdge: .minY)
        }
    }

    private func export(_ photo: Photo, window: NSWindow?) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = photo.originalFilename.isEmpty ? "\(photo.id).jpg" : photo.originalFilename
        let save: (NSApplication.ModalResponse) -> Void = { response in
            guard response == .OK, let destination = panel.url else { return }
            Task {
                guard let url = await PhotoShareDownloads.original(of: photo, client: client) else { return failed("export") }
                try? FileManager.default.removeItem(at: destination)
                do { try FileManager.default.moveItem(at: url, to: destination) } catch { failed("export") }
            }
        }
        if let window { panel.beginSheetModal(for: window, completionHandler: save) } else { save(panel.runModal()) }
    }

    private func addToPhotosLibrary(_ photo: Photo) {
        Task {
            guard await PHPhotoLibrary.requestAuthorization(for: .addOnly) != .denied,
                  let url = await PhotoShareDownloads.original(of: photo, client: client) else { return failed("add to Photos") }
            do {
                try await PHPhotoLibrary.shared().performChanges {
                    let request = PHAssetCreationRequest.forAsset()
                    request.addResource(with: photo.isVideo ? .video : .photo, fileURL: url, options: nil)
                }
            } catch {
                failed("add to Photos")
            }
        }
    }

    private func failed(_ what: String) {
        let alert = NSAlert()
        alert.messageText = "Couldn’t \(what) the photo"
        alert.informativeText = "Check the connection to your TPCloud and try again."
        alert.runModal()
    }
}

/// A menu item that runs a closure.
final class MenuAction: NSMenuItem {
    private let handler: () -> Void

    init(_ title: String, _ image: String, action: @escaping () -> Void) {
        handler = action
        super.init(title: title, action: #selector(run), keyEquivalent: "")
        target = self
        self.image = NSImage(systemSymbolName: image, accessibilityDescription: nil)
    }

    @available(*, unavailable)
    required init(coder: NSCoder) { fatalError() }

    @objc private func run() { handler() }
}
#endif
