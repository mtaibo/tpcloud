public struct SwitchChannelRef: Decodable, Equatable, Sendable {
    public let switchId: String
    public let channel: Int

    public init(switchId: String, channel: Int) {
        self.switchId = switchId
        self.channel = channel
    }
}

public struct Light: Decodable, Equatable, Sendable, Identifiable {
    public let id: String
    public let name: String
    public let map: LightMap
    public var state: LightState?
    public var connection: DeviceConnection?
    public var locked: Bool
    public var master: SwitchChannelRef?
    public var satellites: [SwitchChannelRef]?

    private enum CodingKeys: String, CodingKey {
        case id, name, map, state, connection, locked, master, satellites
    }

    public init(
        id: String,
        name: String,
        map: LightMap,
        state: LightState?,
        connection: DeviceConnection?,
        locked: Bool = false,
        master: SwitchChannelRef? = nil,
        satellites: [SwitchChannelRef]? = nil
    ) {
        self.id = id
        self.name = name
        self.map = map
        self.state = state
        self.connection = connection
        self.locked = locked
        self.master = master
        self.satellites = satellites
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        map = try c.decode(LightMap.self, forKey: .map)
        state = try c.decodeIfPresent(LightState.self, forKey: .state)
        connection = try c.decodeIfPresent(DeviceConnection.self, forKey: .connection)
        locked = try c.decodeIfPresent(Bool.self, forKey: .locked) ?? false
        master = try c.decodeIfPresent(SwitchChannelRef.self, forKey: .master)
        satellites = try c.decodeIfPresent([SwitchChannelRef].self, forKey: .satellites)
    }
}
