import Foundation

/// The computers TPCloud keeps track of (admins only).
public struct MachinesClient: Sendable {
    private struct NameBody: Codable { let name: String }
    private struct Done: Decodable { let ok: Bool }

    private let client: HTTPClient

    public init(client: HTTPClient = HTTPClient(.machines)) {
        self.client = client
    }

    /// Every computer, the server first. `live`: someone's looking, so they report every couple
    /// of seconds instead of every 15.
    public func machines(live: Bool) async throws -> [Machine] {
        try await client.get("/api/machines", query: live ? ["live": "true"] : [:])
    }

    public func rename(_ id: String, to name: String) async throws {
        let _: NameBody = try await client.patch("/api/machines/\(id)", body: NameBody(name: name))
    }

    /// Stops tracking it. The server wants a recent sign-in for this (`IdentityConfirmation`).
    public func remove(_ id: String) async throws {
        let _: Done = try await client.delete("/api/machines/\(id)")
    }
}
