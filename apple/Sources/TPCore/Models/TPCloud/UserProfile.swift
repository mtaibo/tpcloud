import Foundation

public struct UserProfile: Decodable, Equatable, Sendable {
    public let email: String
    public let displayName: String
    public let isAdmin: Bool
    /// The modules this server runs ("store", "home", "brain", "machines"); nil from a server that
    /// doesn't say.
    public var modules: [String]? = nil
    public var externalModules: [ExternalModule]? = nil

    /// Whether to show a module's screens. A server that doesn't say which it runs is taken to
    /// have the ones that were always there.
    public func has(_ module: String) -> Bool {
        modules?.contains(module) ?? (module != "machines")
    }
}

/// A module installed on the server on its own (`tpcloud module add`), with a web page.
public struct ExternalModule: Decodable, Equatable, Sendable, Identifiable {
    public let name: String
    public var title: String? = nil
    public var description: String? = nil
    public var icon: String? = nil
    public var tint: String? = nil
    public var path: String? = nil

    public var id: String { name }

    /// Its page on `server`; nil when the path isn't one of that server's.
    public func url(on server: TPServer) -> URL? {
        guard let path, path.hasPrefix("/"),
              let url = URL(string: path, relativeTo: server.url)?.absoluteURL,
              url.scheme == server.url.scheme, url.host() == server.url.host(), url.port == server.url.port
        else { return nil }
        return url
    }
}
