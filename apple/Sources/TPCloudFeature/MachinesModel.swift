import Foundation
import Observation
import TPCore

/// The computers on screen, asked for every couple of seconds while someone is looking.
@MainActor
@Observable
final class MachinesModel {
    private(set) var machines: [Machine]?
    /// Why there's nothing new: shown over the last answer, or alone when there's none.
    private(set) var problem: String?

    private let client: MachinesClient

    init(client: MachinesClient) {
        self.client = client
    }

    func machine(_ id: String) -> Machine? {
        machines?.first { $0.id == id }
    }

    func load() async {
        do {
            let answer = try await client.machines(live: true)
            guard !Task.isCancelled else { return }
            if answer != machines { machines = answer }
            if problem != nil { problem = nil }
        } catch {
            guard !Task.isCancelled else { return }
            if case .server(403, _) = error as? APIError {
                problem = "Only an admin can see the machines."
            } else {
                problem = "The server isn’t answering. Trying again…"
            }
        }
    }

    /// Runs until its task is cancelled (the screen goes away, or the app leaves the foreground).
    func follow() async {
        while !Task.isCancelled {
            await load()
            try? await Task.sleep(for: .seconds(2))
        }
    }

    func rename(_ machine: Machine, to name: String) async throws {
        try await client.rename(machine.id, to: name)
        await load()
    }

    func remove(_ machine: Machine) async throws {
        try await client.remove(machine.id)
        machines?.removeAll { $0.id == machine.id }
    }
}
