import Foundation
import TPCore

enum PhotoShareDownloads {
    /// Downloads the originals (a few at a time) into a fresh temporary folder, under their own
    /// names, for the share sheet.
    static func originals(of photos: [Photo], client: PhotosClient) async -> [URL] {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("Share-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return await withTaskGroup(of: (Int, URL?).self) { group in
            var results: [(Int, URL?)] = []
            var iterator = photos.enumerated().makeIterator()
            func addNext() {
                guard let (index, photo) = iterator.next() else { return }
                let url = client.originalURL(for: photo)
                let name = photo.originalFilename.isEmpty ? "\(photo.id).jpg" : photo.originalFilename
                let destination = folder.appendingPathComponent("\(index)-\(name)")
                group.addTask {
                    guard let (temp, response) = try? await TPConnection.shared.session.download(for: TPConnection.shared.request(url)),
                          let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else { return (index, nil) }
                    try? FileManager.default.moveItem(at: temp, to: destination)
                    return (index, destination)
                }
            }
            for _ in 0..<4 { addNext() }
            for await result in group {
                results.append(result)
                addNext()
            }
            return results.sorted { $0.0 < $1.0 }.compactMap(\.1)
        }
    }

    /// One original under its own name, in a fresh temporary folder (to copy, share or export).
    static func original(of photo: Photo, client: PhotosClient) async -> URL? {
        guard let downloaded = await originals(of: [photo], client: client).first else { return nil }
        let name = photo.originalFilename.isEmpty ? "\(photo.id).jpg" : photo.originalFilename
        let named = downloaded.deletingLastPathComponent().appendingPathComponent(name)
        return (try? FileManager.default.moveItem(at: downloaded, to: named)) != nil ? named : downloaded
    }
}
