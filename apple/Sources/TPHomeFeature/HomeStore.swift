import Foundation
import TPCore

@MainActor
public final class HomeStore: ObservableObject {
    @Published public internal(set) var blinds: [String: Blind] = [:]
    @Published public internal(set) var lights: [String: Light] = [:]
    @Published public internal(set) var scenes: [HomeScene] = []
    @Published public internal(set) var switches: [LightSwitchInfo] = []
    @Published public private(set) var mapConfig: MapConfig?
    @Published public private(set) var isLoading = false
    @Published public private(set) var loadError: String?
    @Published public private(set) var isSocketConnected = false
    /// The last command that failed, surfaced as an alert.
    @Published public var commandError: String?

    private let client: HomeClient
    private let wsClient: HomeWebSocketClient
    private var eventTask: Task<Void, Never>?
    private var refreshTask: Task<Void, Never>?
    private var pollingTask: Task<Void, Never>?
    private var isHomeVisible = false
    private var lastBackgroundedAt: Date?
    /// False while the app runs without being in the foreground (locked, backgrounded, or
    /// launched by iOS in the background for a photo upload): no socket is opened then.
    private var isAppActive = false

    private static let pollingInterval: Duration = .seconds(25)
    private static let staleBackgroundThreshold: TimeInterval = 15

    public init(client: HomeClient, wsClient: HomeWebSocketClient) {
        self.client = client
        self.wsClient = wsClient
    }

    public var hasData: Bool {
        !blinds.isEmpty || !lights.isEmpty
    }

    public var onlineLitLights: [Light] {
        lights.values.filter { $0.connection?.online == true && $0.state?.on == true }
    }

    public var turnableLitLights: [Light] {
        turnableLitLights(isAdmin: false)
    }

    public func turnableLitLights(isAdmin: Bool) -> [Light] {
        isAdmin ? onlineLitLights : onlineLitLights.filter { !$0.locked }
    }

    /// Starts the WebSocket listener (if not already running) and loads initial state.
    public func start() async {
        startSocketIfNeeded()
        await refresh(silent: hasData)
    }

    /// Rebuilds the WebSocket (e.g. after sign-in or switching networks) and refreshes everything.
    public func restart() async {
        eventTask?.cancel()
        eventTask = nil
        isSocketConnected = false
        startSocketIfNeeded()
        await refresh(forceMap: true, silent: hasData)
        if isHomeVisible {
            startPollingIfNeeded()
        }
    }

    /// Tears down background tasks on sign-out.
    public func stop() {
        eventTask?.cancel()
        eventTask = nil
        pollingTask?.cancel()
        pollingTask = nil
        refreshTask?.cancel()
        refreshTask = nil
        isSocketConnected = false
        isHomeVisible = false
    }

    /// Called whenever the user opens the Home tab: refreshes immediately and runs a light
    /// backup poll while Home remains visible so states never drift.
    public func enterHome() async {
        isHomeVisible = true
        startSocketIfNeeded()
        startPollingIfNeeded()
        await refresh(silent: hasData)
    }

    /// Called when leaving the Home tab: stops periodic polling (socket stays alive).
    public func leaveHome() {
        isHomeVisible = false
        pollingTask?.cancel()
        pollingTask = nil
    }

    /// Called from `RootView` on `scenePhase` changes: tears down background socket/polling
    /// cleanly on lock/background so iOS never suspends with live keepalive sockets, then
    /// reconnects and resyncs when returning to the foreground.
    public func handleScenePhaseChange(isActive: Bool) {
        isAppActive = isActive
        if !isActive {
            lastBackgroundedAt = Date()
            pollingTask?.cancel()
            pollingTask = nil
            eventTask?.cancel()
            eventTask = nil
            isSocketConnected = false
            return
        }

        let backgroundDuration = lastBackgroundedAt.map { Date().timeIntervalSince($0) } ?? 0
        lastBackgroundedAt = nil

        if isHomeVisible {
            startPollingIfNeeded()
        }

        if isHomeVisible || !hasData || backgroundDuration >= Self.staleBackgroundThreshold {
            Task { [weak self] in
                guard let self else { return }
                await self.restart()
            }
        } else {
            startSocketIfNeeded()
        }
    }

    /// Sets whether the app is in the foreground without the reconnect/teardown logic of
    /// `handleScenePhaseChange` (used at launch, before any phase change is observed).
    public func setAppActive(_ isActive: Bool) {
        isAppActive = isActive
    }

    /// Whether the WebSocket listener is running (for tests).
    var isListening: Bool { eventTask != nil }

    private func startSocketIfNeeded() {
        guard eventTask == nil, isAppActive else { return }
        eventTask = Task { [weak self] in
            guard let self else { return }
            for await event in self.wsClient.events() {
                if Task.isCancelled { break }
                self.apply(event)
            }
        }
    }

    private func startPollingIfNeeded() {
        guard pollingTask == nil else { return }
        pollingTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: Self.pollingInterval)
                if Task.isCancelled { break }
                guard let self, self.isHomeVisible else { break }
                await self.refresh(silent: true)
            }
        }
    }

    /// Coalesced, fault-tolerant refresh:
    /// - Deduplicates concurrent calls.
    /// - Caches `mapConfig` after first load unless `forceMap` is requested.
    /// - Fetches blinds, lights and scenes independently so a partial error never blanks the UI.
    public func refresh(forceMap: Bool = false, silent: Bool = false) async {
        if let existing = refreshTask, !forceMap {
            await existing.value
            return
        }

        let task = Task { [weak self] in
            guard let self else { return }
            await self.performRefresh(forceMap: forceMap, silent: silent)
        }
        refreshTask = task
        await task.value
        if refreshTask == task {
            refreshTask = nil
        }
    }

    private func performRefresh(forceMap: Bool, silent: Bool) async {
        let showSpinner = !silent && !hasData
        if showSpinner { isLoading = true }
        if !silent { loadError = nil }

        let shouldFetchMap = forceMap || mapConfig == nil

        async let blindsOutcome: Result<[Blind], Error> = {
            do { return .success(try await client.blinds()) }
            catch { return .failure(error) }
        }()
        async let lightsOutcome: Result<[Light], Error> = {
            do { return .success(try await client.lights()) }
            catch { return .failure(error) }
        }()
        async let scenesOutcome: Result<[HomeScene], Error> = {
            do { return .success(try await client.scenes()) }
            catch { return .failure(error) }
        }()
        async let mapOutcome: Result<MapConfig, Error>? = shouldFetchMap ? {
            do { return .success(try await client.mapConfig()) }
            catch { return .failure(error) }
        }() : nil

        let (blindsRes, lightsRes, scenesRes, mapRes) = await (blindsOutcome, lightsOutcome, scenesOutcome, mapOutcome)

        var anyCoreSucceeded = false
        var firstError: Error?

        switch blindsRes {
        case .success(let list):
            blinds = Dictionary(uniqueKeysWithValues: list.map { ($0.id, $0) })
            anyCoreSucceeded = true
        case .failure(let err):
            firstError = firstError ?? err
        }

        switch lightsRes {
        case .success(let list):
            lights = Dictionary(uniqueKeysWithValues: list.map { ($0.id, $0) })
            anyCoreSucceeded = true
        case .failure(let err):
            firstError = firstError ?? err
        }

        if case .success(let list) = scenesRes {
            scenes = list
        }

        if let mapRes {
            switch mapRes {
            case .success(let cfg):
                mapConfig = cfg
            case .failure(let err):
                firstError = firstError ?? err
            }
        }

        if anyCoreSucceeded {
            loadError = nil
        } else if let firstError, !silent || !hasData {
            loadError = apiErrorMessage(firstError)
        }

        if showSpinner { isLoading = false }
    }

    public func refreshScenes() async {
        if let fetched = try? await client.scenes() {
            scenes = fetched
        }
    }

    public func refreshSwitches() async {
        if let fetched = try? await client.switches() {
            switches = fetched
        }
    }

    func apply(_ event: HomeEvent) {
        switch event {
        case .connected:
            isSocketConnected = true
            // Parity with web socket.js: catch up with anything that changed while disconnected
            Task { [weak self] in
                await self?.refresh(silent: true)
            }
        case .disconnected:
            isSocketConnected = false
        case .deviceOnline(let id):
            setOnline(id: id, online: true)
        case .deviceOffline(let id):
            setOnline(id: id, online: false)
        case .deviceState(let id, let position, let motorState):
            blinds[id]?.state = BlindState(position: position, motorState: motorState)
        case .lightState(let id, let on):
            lights[id]?.state = LightState(on: on)
        case .deviceLock(let id, let locked):
            if blinds[id] != nil { blinds[id]?.locked = locked }
            if lights[id] != nil { lights[id]?.locked = locked }
        case .scenesUpdated:
            Task { [weak self] in
                await self?.refreshScenes()
            }
        case .sceneTriggered:
            break
        }
    }

    private func setOnline(id: String, online: Bool) {
        if blinds[id] != nil {
            blinds[id]?.connection = DeviceConnection(online: online, lastSeen: blinds[id]?.connection?.lastSeen)
        }
        if lights[id] != nil {
            lights[id]?.connection = DeviceConnection(online: online, lastSeen: lights[id]?.connection?.lastSeen)
        }
    }

    // MARK: - Device commands

    public func sendUp(_ id: String) async {
        await send { try await client.up(id) }
    }

    public func sendDown(_ id: String) async {
        await send { try await client.down(id) }
    }

    public func sendStop(_ id: String) async {
        await send { try await client.stop(id) }
    }

    public func sendSet(_ id: String, position: Int) async {
        await send { try await client.set(id, position: position) }
    }

    public func toggleLight(_ id: String, isAdmin: Bool = false) async {
        if !isAdmin, let light = lights[id], light.locked {
            commandError = "This light is locked."
            return
        }
        await send { try await client.toggleLight(id) }
    }

    public func turnLightOn(_ id: String) async {
        await send { try await client.turnLightOn(id) }
    }

    public func turnLightOff(_ id: String) async {
        await send { try await client.turnLightOff(id) }
    }

    public func turnOffLights(_ ids: [String]) async {
        for id in ids {
            try? await client.turnLightOff(id)
        }
    }

    public func setLocked(_ id: String, locked: Bool) async {
        let previousBlind = blinds[id]?.locked
        let previousLight = lights[id]?.locked
        if blinds[id] != nil { blinds[id]?.locked = locked }
        if lights[id] != nil { lights[id]?.locked = locked }
        do {
            try await client.setLocked(id, locked: locked)
        } catch {
            if let previousBlind { blinds[id]?.locked = previousBlind }
            if let previousLight { lights[id]?.locked = previousLight }
            commandError = apiErrorMessage(error)
        }
    }

    // MARK: - Scenes

    public func runScene(_ id: Int) async {
        await send { _ = try await client.runScene(id) }
    }

    public func createScene(_ payload: HomeScenePayload) async -> Bool {
        do {
            _ = try await client.createScene(payload)
            await refreshScenes()
            return true
        } catch {
            commandError = apiErrorMessage(error)
            return false
        }
    }

    public func updateScene(_ id: Int, _ payload: HomeScenePayload) async -> Bool {
        do {
            _ = try await client.updateScene(id, payload)
            await refreshScenes()
            return true
        } catch {
            commandError = apiErrorMessage(error)
            return false
        }
    }

    public func deleteScene(_ id: Int) async -> Bool {
        do {
            try await client.deleteScene(id)
            await refresh(silent: true)
            return true
        } catch {
            commandError = apiErrorMessage(error)
            return false
        }
    }

    public func assignScene(_ sceneId: Int?, toSwitch switchId: String, channel: Int) async -> Bool {
        do {
            let allSwitches = try await client.switches()
            switches = allSwitches
            guard let sw = allSwitches.first(where: { $0.id == switchId }) else {
                commandError = "Switch \(switchId) not found."
                return false
            }
            var updated = sw.bindings
            guard let idx = updated.firstIndex(where: { $0.channel == channel }) else {
                commandError = "Button \(channel + 1) not found on \(switchId)."
                return false
            }
            updated[idx].sceneId = sceneId
            try await client.updateSwitchChannels(switchId, bindings: updated)
            await refresh(silent: true)
            await refreshSwitches()
            return true
        } catch {
            commandError = apiErrorMessage(error)
            return false
        }
    }

    private func send(_ command: () async throws -> Void) async {
        do {
            try await command()
        } catch {
            commandError = apiErrorMessage(error)
        }
    }
}
