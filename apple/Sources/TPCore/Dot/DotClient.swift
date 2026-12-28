import Foundation

/// One of the owner's computers, as the TPDot module sees it.
public struct DotComputer: Decodable, Equatable, Sendable, Identifiable {
    public struct Session: Decodable, Equatable, Sendable, Identifiable {
        public let name: String
        public let cwd: String
        public let `where`: String
        /// What closes it; empty for one open in a terminal of its own.
        public let ref: String
        public let busy: Bool
        public let asking: Bool
        public var pid: Int? = nil

        public var id: String { ref.isEmpty ? "\(pid ?? 0) \(cwd)" : ref }
    }

    public enum Action: String, Sendable {
        case off, open, close
        case pickUp = "catch"
    }

    public let id: String
    public let name: String
    public let on: Bool
    /// It can be turned on from afar.
    public let wakes: Bool
    public var error: String? = nil
    public var info: [String: String]? = nil
    public var sessions: [Session]? = nil
    /// Where a session can be started.
    public var folders: [String]? = nil
    public var locked: Bool? = nil
    public var passkeys: Int? = nil
    public var actions: [String]? = nil

    /// The computer obeys a passkey it trusts, and nothing else.
    public func can(_ action: Action) -> Bool {
        on && locked != true && (passkeys ?? 0) > 0 && actions?.contains(action.rawValue) == true
    }

    public var needsPasskey: Bool { on && error == nil && passkeys == 0 }
}

/// The TPDot module (admins only): the owner's computers and the Claude sessions on them.
public struct DotClient: Sendable {
    public static let module = "dot"

    private struct State: Decodable { let computers: [DotComputer] }
    private struct Wake: Encodable { let computer: String }
    private struct Done: Decodable { let ok: Bool }

    private let client: HTTPClient

    public init(client: HTTPClient = HTTPClient(.dot)) {
        self.client = client
    }

    public func computers() async throws -> [DotComputer] {
        let state: State = try await client.get("/api/state")
        return state.computers
    }

    public func wake(_ computer: String) async throws {
        let _: Done = try await client.post("/api/wake", body: Wake(computer: computer))
    }

    /// TPDot's own page for one action: what changes a computer needs the passkey, and an app can
    /// only use passkeys of domains in its entitlements. It comes back to `tpcloud://dot`.
    public static func page(for action: DotComputer.Action, on computer: String, session: String? = nil, at network: URL) -> URL {
        var items = [URLQueryItem(name: "do", value: action.rawValue), URLQueryItem(name: "computer", value: computer)]
        if let session { items.append(URLQueryItem(name: "session", value: session)) }
        return network.appending(path: "dot/").appending(queryItems: items)
    }

    /// What the page says it did.
    public static func result(_ callback: URL) -> (ok: Bool, said: String) {
        let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems ?? []
        let value = { (name: String) in items.first { $0.name == name }?.value?.replacing("+", with: " ") }
        return (value("ok") == "1", value("said") ?? "")
    }
}
