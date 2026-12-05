public struct Blind: Decodable, Equatable, Sendable, Identifiable {
    public let id: String
    public let name: String
    public let map: BlindMap
    public let prefs: BlindPrefs
    public var state: BlindState?
    public var connection: DeviceConnection?
    public var locked: Bool

    private enum CodingKeys: String, CodingKey {
        case id, name, map, prefs, state, connection, locked
    }

    public init(
        id: String,
        name: String,
        map: BlindMap,
        prefs: BlindPrefs,
        state: BlindState?,
        connection: DeviceConnection?,
        locked: Bool = false
    ) {
        self.id = id
        self.name = name
        self.map = map
        self.prefs = prefs
        self.state = state
        self.connection = connection
        self.locked = locked
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        map = try c.decode(BlindMap.self, forKey: .map)
        prefs = try c.decode(BlindPrefs.self, forKey: .prefs)
        state = try c.decodeIfPresent(BlindState.self, forKey: .state)
        connection = try c.decodeIfPresent(DeviceConnection.self, forKey: .connection)
        locked = try c.decodeIfPresent(Bool.self, forKey: .locked) ?? false
    }
}
