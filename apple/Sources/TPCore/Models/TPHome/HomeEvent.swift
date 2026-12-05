public enum HomeEvent: Equatable, Sendable {
    case connected
    case disconnected
    case deviceOnline(id: String)
    case deviceOffline(id: String)
    case deviceState(id: String, position: Int, motorState: Int)
    case lightState(id: String, on: Bool)
    case deviceLock(id: String, locked: Bool)
    case scenesUpdated
    case sceneTriggered(sceneId: Int, switchId: String?, channel: Int?)
}
