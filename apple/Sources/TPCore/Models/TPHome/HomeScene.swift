public struct HomeSceneAction: Codable, Equatable, Hashable, Sendable {
    public var kind: String      // "light" | "blind" | "all_lights"
    public var id: String?
    public var op: String        // on|off|toggle or up|down|stop|set
    public var value: Int?       // 0..100 for blind "set"

    public init(kind: String, id: String? = nil, op: String, value: Int? = nil) {
        self.kind = kind
        self.id = id
        self.op = op
        self.value = value
    }
}

public struct SceneButtonBinding: Decodable, Equatable, Sendable, Hashable {
    public let switchId: String
    public let channel: Int
    public let name: String

    public init(switchId: String, channel: Int, name: String = "") {
        self.switchId = switchId
        self.channel = channel
        self.name = name
    }
}

public struct HomeScene: Decodable, Equatable, Sendable, Identifiable {
    public let id: Int
    public let name: String
    public let icon: String
    public let actions: [HomeSceneAction]
    public let bindings: [SceneButtonBinding]

    private enum CodingKeys: String, CodingKey {
        case id, name, icon, actions, bindings
    }

    public init(
        id: Int,
        name: String,
        icon: String = "sparkles",
        actions: [HomeSceneAction] = [],
        bindings: [SceneButtonBinding] = []
    ) {
        self.id = id
        self.name = name
        self.icon = icon
        self.actions = actions
        self.bindings = bindings
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        icon = try c.decodeIfPresent(String.self, forKey: .icon) ?? "sparkles"
        actions = try c.decodeIfPresent([HomeSceneAction].self, forKey: .actions) ?? []
        bindings = try c.decodeIfPresent([SceneButtonBinding].self, forKey: .bindings) ?? []
    }
}

public struct HomeScenePayload: Encodable, Sendable {
    public let name: String
    public let icon: String
    public let actions: [HomeSceneAction]

    public init(name: String, icon: String = "sparkles", actions: [HomeSceneAction]) {
        self.name = name
        self.icon = icon
        self.actions = actions
    }
}

public struct HomeSceneRunResult: Decodable, Equatable, Sendable {
    public let sceneId: Int
    public let name: String
    public let executed: Int
    public let skippedLocked: Int
}

public struct SwitchChannelInfo: Codable, Equatable, Sendable, Identifiable {
    public var id: Int { channel }
    public var channel: Int
    public var name: String
    public var lightId: String?
    public var role: Int
    public var relayIdx: Int
    public var powerOn: Int
    public var locked: Bool
    public var sceneId: Int?

    public init(
        channel: Int,
        name: String = "",
        lightId: String? = nil,
        role: Int = 1,
        relayIdx: Int = 0,
        powerOn: Int = 2,
        locked: Bool = false,
        sceneId: Int? = nil
    ) {
        self.channel = channel
        self.name = name
        self.lightId = lightId
        self.role = role
        self.relayIdx = relayIdx
        self.powerOn = powerOn
        self.locked = locked
        self.sceneId = sceneId
    }
}

public struct LightSwitchInfo: Decodable, Equatable, Sendable, Identifiable {
    public let id: String
    public let name: String
    public let channels: Int
    public let configSynced: Bool
    public let locked: Bool
    public let bindings: [SwitchChannelInfo]

    private enum CodingKeys: String, CodingKey {
        case id, name, channels, configSynced, locked, bindings
    }

    public init(
        id: String,
        name: String,
        channels: Int = 1,
        configSynced: Bool = false,
        locked: Bool = false,
        bindings: [SwitchChannelInfo] = []
    ) {
        self.id = id
        self.name = name
        self.channels = channels
        self.configSynced = configSynced
        self.locked = locked
        self.bindings = bindings
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        channels = try c.decodeIfPresent(Int.self, forKey: .channels) ?? 1
        configSynced = try c.decodeIfPresent(Bool.self, forKey: .configSynced) ?? false
        locked = try c.decodeIfPresent(Bool.self, forKey: .locked) ?? false
        bindings = try c.decodeIfPresent([SwitchChannelInfo].self, forKey: .bindings) ?? []
    }
}
