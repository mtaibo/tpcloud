import Synchronization

/// A value that is settled once by whichever callback gets there first; later `finish` calls are
/// ignored. Wraps a `CheckedContinuation` so callbacks that may fire twice (or race a timeout)
/// can never resume it twice, and a `finish` that comes before anyone waits is kept, not lost.
final class OneShot<Value: Sendable>: Sendable {
    private enum State {
        case idle
        case waiting(CheckedContinuation<Value, Never>)
        case finished(Value)
    }

    private let state = Mutex<State>(.idle)

    /// Settles the value. Returns whether this call was the one that did it.
    @discardableResult
    func finish(_ value: Value) -> Bool {
        let (settled, waiter): (Bool, CheckedContinuation<Value, Never>?) = state.withLock { state in
            switch state {
            case .idle:
                state = .finished(value)
                return (true, nil)
            case .waiting(let continuation):
                state = .finished(value)
                return (true, continuation)
            case .finished:
                return (false, nil)
            }
        }
        waiter?.resume(returning: value)
        return settled
    }

    /// Waits for the value. `start` runs once the waiter is in place (kick off the callback there).
    func value(start: () -> Void = {}) async -> Value {
        await withCheckedContinuation { continuation in
            let ready: Value? = state.withLock { state in
                switch state {
                case .idle:
                    state = .waiting(continuation)
                    return nil
                case .finished(let value):
                    return value
                case .waiting:
                    preconditionFailure("OneShot awaited twice")
                }
            }
            if let ready {
                continuation.resume(returning: ready)
            } else {
                start()
            }
        }
    }
}
