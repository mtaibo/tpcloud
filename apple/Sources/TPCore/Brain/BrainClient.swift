import Foundation

public struct BrainClient: Sendable {
    private let client: HTTPClient

    public init(client: HTTPClient) {
        self.client = client
    }

    public func dashboard() async throws -> BrainDashboard {
        try await client.get("/api/dashboard")
    }

    public func tasks(state: String? = nil, includeInbox: Bool = true) async throws -> BrainTasksResponse {
        var query: [String: String] = ["include_inbox": includeInbox ? "true" : "false"]
        if let state { query["state"] = state }
        return try await client.get("/api/tasks", query: query)
    }

    public func captureTask(text: String, title: String? = nil) async throws {
        struct Body: Encodable {
            let text: String
            let title: String?
        }
        struct Response: Decodable { let path: String? }
        let _: Response = try await client.post("/api/tasks/inbox", body: Body(text: text, title: title))
    }

    public func updateTaskState(path: String, state: String) async throws {
        struct Body: Encodable {
            let path: String
            let state: String
        }
        struct Response: Decodable { let path: String? }
        let _: Response = try await client.patch("/api/tasks", body: Body(path: path, state: state))
    }

    public func search(query: String, limit: Int = 20) async throws -> [BrainSearchResult] {
        try await client.get("/api/search", query: ["q": query, "limit": String(limit)])
    }

    public func list(branch: String = "") async throws -> BrainBranchListing {
        try await client.get("/api/list", query: branch.isEmpty ? [:] : ["branch": branch])
    }

    public func readNote(path: String) async throws -> BrainNote {
        try await client.get("/api/note", query: ["path": path])
    }

    public func proposals() async throws -> [BrainProposal] {
        try await client.get("/api/proposals", query: ["status": "pending"])
    }

    public func approveRequest(id: String, duration: String = "hour") async throws {
        struct Body: Encodable { let duration: String }
        struct Response: Decodable { let accepted: String? }
        let _: Response = try await client.post("/api/requests/\(id)/approve", body: Body(duration: duration))
    }

    /// Adds an entry to a series, or updates the one with the same `key` (the server answers
    /// `added`, `corrected` or `unchanged`), so sending the same record again is harmless.
    @discardableResult
    public func logRecord(_ record: HealthRecord, source: String) async throws -> String? {
        struct Body: Encodable {
            let note: String
            let data: [String: RecordValue]
            let at: String
            let key: String
            let source: String
        }
        struct Response: Decodable { let action: String? }
        let response: Response = try await client.post(
            "/api/records",
            body: Body(note: record.note, data: record.data, at: record.at, key: record.key, source: source)
        )
        return response.action
    }

    /// Removes the entry a source sent under `key` (absent is fine).
    public func deleteRecord(note: String, key: String, source: String) async throws {
        struct Response: Decodable { let action: String? }
        let _: Response = try await client.delete(
            "/api/records/by-key",
            query: ["note": note, "key": key, "source": source]
        )
    }

    public func rejectProposal(id: String) async throws {
        struct Response: Decodable { let rejected: String? }
        let _: Response = try await client.post("/api/proposals/\(id)/reject")
    }
}
