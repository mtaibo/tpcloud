public struct HomeClient: Sendable {
    private let client: HTTPClient

    public init(client: HTTPClient) {
        self.client = client
    }

    public func blinds() async throws -> [Blind] {
        try await client.get("/api/devices/blinds")
    }

    public func lights() async throws -> [Light] {
        try await client.get("/api/devices/lights")
    }

    public func switches() async throws -> [LightSwitchInfo] {
        try await client.get("/api/devices/switches")
    }

    public func mapConfig() async throws -> MapConfig {
        try await client.get("/api/config/map")
    }

    public func up(_ id: String) async throws {
        try await client.post("/api/commands/\(id)/up")
    }

    public func down(_ id: String) async throws {
        try await client.post("/api/commands/\(id)/down")
    }

    public func stop(_ id: String) async throws {
        try await client.post("/api/commands/\(id)/stop")
    }

    public func set(_ id: String, position: Int) async throws {
        try await client.post("/api/commands/\(id)/set/\(position)")
    }

    public func toggleLight(_ id: String) async throws {
        try await client.post("/api/commands/\(id)/toggle")
    }

    public func turnLightOn(_ id: String) async throws {
        try await client.post("/api/commands/\(id)/on")
    }

    public func turnLightOff(_ id: String) async throws {
        try await client.post("/api/commands/\(id)/off")
    }

    public func setLocked(_ id: String, locked: Bool) async throws {
        try await client.post("/api/admin/\(id)/\(locked ? "lock" : "unlock")")
    }

    public func updateSwitchChannels(_ switchId: String, bindings: [SwitchChannelInfo]) async throws {
        struct Body: Encodable { let bindings: [SwitchChannelInfo] }
        let _: EmptyHomeResponse = try await client.put("/api/devices/switches/\(switchId)/channels", body: Body(bindings: bindings))
    }

    // MARK: - Scenes

    public func scenes() async throws -> [HomeScene] {
        try await client.get("/api/scenes")
    }

    public func createScene(_ payload: HomeScenePayload) async throws -> HomeScene {
        try await client.post("/api/scenes", body: payload)
    }

    public func updateScene(_ id: Int, _ payload: HomeScenePayload) async throws -> HomeScene {
        try await client.put("/api/scenes/\(id)", body: payload)
    }

    public func deleteScene(_ id: Int) async throws {
        let _: EmptyHomeResponse = try await client.delete("/api/scenes/\(id)")
    }

    public func runScene(_ id: Int) async throws -> HomeSceneRunResult {
        try await client.post("/api/scenes/\(id)/run")
    }
}

private struct EmptyHomeResponse: Decodable {}
