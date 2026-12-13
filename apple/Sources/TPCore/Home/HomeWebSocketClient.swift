import Foundation

/// Resilient push WebSocket stream for tphome device events.
/// Emits `.connected` once the handshake is live (verified by ping) and `.disconnected` on drop,
/// sends keepalive pings every 15 s (5 s timeout) so iOS never gets stuck on zombie sockets
/// after backgrounding or Wi-Fi/5G switches, and reconnects with a light 1 s → 3 s → 5 s backoff.
public final class HomeWebSocketClient: Sendable {
    private let fixedURL: URL?
    private let session: URLSession

    private static let pingInterval: Duration = .seconds(15)
    private static let pingTimeout: Duration = .seconds(5)
    private static let backoffSeconds: [Int] = [1, 3, 5]

    /// `url` nil: the network in use, read again on every reconnection.
    public init(url: URL? = nil, session: URLSession = TPConnection.shared.session) {
        self.fixedURL = url
        self.session = session
    }

    private var url: URL { fixedURL ?? TPServer.current.homeWebSocketURL }

    public func events() -> AsyncStream<HomeEvent> {
        AsyncStream { continuation in
            let task = Task {
                var attempt = 0
                while !Task.isCancelled {
                    let wasConnected = await Self.runConnection(
                        url: self.url,
                        session: session,
                        continuation: continuation
                    )
                    if Task.isCancelled { break }
                    if wasConnected {
                        attempt = 0
                    } else {
                        attempt = min(attempt + 1, Self.backoffSeconds.count - 1)
                    }
                    let delay = Self.backoffSeconds[attempt]
                    try? await Task.sleep(for: .seconds(delay))
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    private static func runConnection(
        url: URL,
        session: URLSession,
        continuation: AsyncStream<HomeEvent>.Continuation
    ) async -> Bool {
        let webSocketTask = session.webSocketTask(with: TPConnection.shared.request(url))
        webSocketTask.resume()
        defer { webSocketTask.cancel(with: .goingAway, reason: nil) }

        // Confirm the handshake is alive before reporting .connected
        guard await sendPing(webSocketTask, timeout: pingTimeout) else {
            continuation.yield(.disconnected)
            return false
        }

        continuation.yield(.connected)

        // Periodic keepalive ping so zombie sockets after iOS suspend or Wi-Fi/5G handoff drop quickly
        let keepalive = Task {
            while !Task.isCancelled {
                try? await Task.sleep(for: pingInterval)
                if Task.isCancelled { break }
                let alive = await sendPing(webSocketTask, timeout: pingTimeout)
                if !alive {
                    webSocketTask.cancel(with: .abnormalClosure, reason: nil)
                    break
                }
            }
        }
        defer { keepalive.cancel() }

        while !Task.isCancelled {
            do {
                let message = try await webSocketTask.receive()
                guard case .string(let text) = message, let event = decode(text) else { continue }
                continuation.yield(event)
            } catch {
                continuation.yield(.disconnected)
                return true
            }
        }

        continuation.yield(.disconnected)
        return true
    }

    /// Pings and waits for the pong, at most `timeout`. URLSession can call a ping's pong handler
    /// more than once (seen when the socket is torn down with a ping in flight, e.g. on lock),
    /// and resuming a continuation twice traps, so every outcome (pong, error, timeout,
    /// cancellation) goes through one `OneShot` and only the first one counts.
    private static func sendPing(_ task: URLSessionWebSocketTask, timeout: Duration) async -> Bool {
        let result = OneShot<Bool>()
        let timer = Task {
            try? await Task.sleep(for: timeout)
            result.finish(false)
        }
        let alive = await withTaskCancellationHandler {
            await result.value {
                task.sendPing { error in
                    result.finish(error == nil)
                }
            }
        } onCancel: {
            result.finish(false)
        }
        timer.cancel()
        if !alive {
            task.cancel(with: .abnormalClosure, reason: nil)
        }
        return alive
    }

    /// Two-stage decode of the `{"event": str, "data": {...}}` envelope: peek `event` to know
    /// which shape `data` should be, then pull the fields that shape needs. Unknown events drop silently.
    static func decode(_ text: String) -> HomeEvent? {
        guard let data = text.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let event = object["event"] as? String else { return nil }

        let payload = object["data"] as? [String: Any] ?? [:]

        switch event {
        case "device_online":
            guard let id = payload["id"] as? String else { return nil }
            return .deviceOnline(id: id)
        case "device_offline":
            guard let id = payload["id"] as? String else { return nil }
            return .deviceOffline(id: id)
        case "device_state":
            guard let id = payload["id"] as? String,
                  let state = payload["state"] as? [String: Any] else { return nil }
            if let on = state["on"] as? Bool {
                return .lightState(id: id, on: on)
            }
            if let position = state["position"] as? Int,
               let motorState = state["motor_state"] as? Int {
                return .deviceState(id: id, position: position, motorState: motorState)
            }
            return nil
        case "device_lock":
            guard let id = payload["id"] as? String,
                  let locked = payload["locked"] as? Bool else { return nil }
            return .deviceLock(id: id, locked: locked)
        case "scenes_updated":
            return .scenesUpdated
        case "scene_triggered":
            guard let sceneId = payload["scene_id"] as? Int else { return nil }
            return .sceneTriggered(
                sceneId: sceneId,
                switchId: payload["switch_id"] as? String,
                channel: payload["channel"] as? Int
            )
        default:
            return nil
        }
    }
}
