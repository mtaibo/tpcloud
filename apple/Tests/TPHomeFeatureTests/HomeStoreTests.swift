import Foundation
import Testing
import TPCore
@testable import TPHomeFeature

@MainActor
@Suite struct HomeStoreTests {
    private func makeStore() -> HomeStore {
        HomeStore(
            client: HomeClient(client: HTTPClient(baseURL: URL(string: "https://example.invalid")!)),
            wsClient: HomeWebSocketClient(url: URL(string: "wss://example.invalid/api/ws")!)
        )
    }

    @Test func deviceStateUpdatesPositionWithoutTouchingOnline() {
        let store = makeStore()
        store.blinds = [
            "blind-1": Blind(
                id: "blind-1",
                name: "Salon",
                map: BlindMap(x: 0, y: 0, width: 10, height: 20),
                prefs: BlindPrefs(upTime: 1, downTime: 1, downPos: 0, invertedRelays: false),
                state: BlindState(position: 10, motorState: 0),
                connection: DeviceConnection(online: true, lastSeen: nil)
            )
        ]

        store.apply(.deviceState(id: "blind-1", position: 42, motorState: 2))

        #expect(store.blinds["blind-1"]?.state == BlindState(position: 42, motorState: 2))
        #expect(store.blinds["blind-1"]?.connection?.online == true)
    }

    @Test func deviceOnlineUpdatesOnlineWithoutTouchingPosition() {
        let store = makeStore()
        store.blinds = [
            "blind-1": Blind(
                id: "blind-1",
                name: "Salon",
                map: BlindMap(x: 0, y: 0, width: 10, height: 20),
                prefs: BlindPrefs(upTime: 1, downTime: 1, downPos: 0, invertedRelays: false),
                state: BlindState(position: 10, motorState: 0),
                connection: DeviceConnection(online: false, lastSeen: nil)
            )
        ]

        store.apply(.deviceOnline(id: "blind-1"))

        #expect(store.blinds["blind-1"]?.connection?.online == true)
        #expect(store.blinds["blind-1"]?.state == BlindState(position: 10, motorState: 0))
    }

    @Test func deviceOfflineUpdatesLightOnlineState() {
        let store = makeStore()
        store.lights = [
            "light-1": Light(
                id: "light-1",
                name: "Cocina",
                map: LightMap(x: 0, y: 0),
                state: LightState(on: true),
                connection: DeviceConnection(online: true, lastSeen: nil)
            )
        ]

        store.apply(.deviceOffline(id: "light-1"))

        #expect(store.lights["light-1"]?.connection?.online == false)
        #expect(store.lights["light-1"]?.state == LightState(on: true))
    }

    @Test func lightStateAndLockEventsUpdateLight() {
        let store = makeStore()
        store.lights = [
            "L0502": Light(
                id: "L0502",
                name: "Pasillo",
                map: LightMap(x: 10, y: 20),
                state: LightState(on: false),
                connection: DeviceConnection(online: true, lastSeen: nil)
            )
        ]

        store.apply(.lightState(id: "L0502", on: true))
        #expect(store.lights["L0502"]?.state == LightState(on: true))

        store.apply(.deviceLock(id: "L0502", locked: true))
        #expect(store.lights["L0502"]?.locked == true)
    }

    @Test func socketLifecycleEventsTrackConnection() {
        let store = makeStore()
        #expect(store.isSocketConnected == false)

        store.apply(.connected)
        #expect(store.isSocketConnected == true)

        store.apply(.disconnected)
        #expect(store.isSocketConnected == false)
    }

    @Test func adminIncludesLockedLightsInTurnableLitLights() {
        let store = makeStore()
        store.lights = [
            "L0101": Light(
                id: "L0101",
                name: "Salon",
                map: LightMap(x: 0, y: 0),
                state: LightState(on: true),
                connection: DeviceConnection(online: true, lastSeen: nil),
                locked: true
            ),
            "L0102": Light(
                id: "L0102",
                name: "Cocina",
                map: LightMap(x: 10, y: 10),
                state: LightState(on: true),
                connection: DeviceConnection(online: true, lastSeen: nil),
                locked: false
            ),
        ]

        #expect(store.turnableLitLights(isAdmin: false).map(\.id) == ["L0102"])
        #expect(Set(store.turnableLitLights(isAdmin: true).map(\.id)) == Set(["L0101", "L0102"]))
    }

    @Test func backgroundScenePhaseDisconnectsSocketCleanly() {
        let store = makeStore()
        store.apply(.connected)
        #expect(store.isSocketConnected == true)

        store.handleScenePhaseChange(isActive: false)
        #expect(store.isSocketConnected == false)
    }

    /// iOS launches the app in the background for photo uploads; Home must not open its socket
    /// then (it used to, and its keepalive pings were where the lock crashes came from).
    @Test func socketWaitsForForeground() async {
        let store = makeStore()
        store.setAppActive(false)
        await store.restart()
        #expect(store.isListening == false)

        store.handleScenePhaseChange(isActive: true)  // restarts in a Task (no data yet)
        for _ in 0..<1_000 where !store.isListening { await Task.yield() }
        #expect(store.isListening == true)

        store.handleScenePhaseChange(isActive: false)
        #expect(store.isListening == false)
        store.stop()
    }
}
