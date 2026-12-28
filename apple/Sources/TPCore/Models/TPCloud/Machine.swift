import Foundation

/// One of the owner's computers, as the server sees it (`/machines/api/machines`).
public struct Machine: Decodable, Equatable, Sendable, Identifiable {
    public enum State: String, Decodable, Sendable {
        case on, off, asleep, restarting
        /// It's on, but the program that reports from it isn't running.
        case silent
        /// It stopped answering without saying goodbye.
        case lost
        /// Added, and not heard from yet.
        case new

        /// A state from a newer server is shown as not answering, like the web does.
        public init(from decoder: Decoder) throws {
            self = Self(rawValue: try decoder.singleValueContainer().decode(String.self)) ?? .lost
        }
    }

    public let id: String
    public let name: String
    /// The server itself, which can't be renamed or removed.
    public let host: Bool
    public let state: State
    /// Unix time.
    public let since: Double?
    public let seen: Double?
    public let report: MachineReport?

    /// Its report says what it's doing now, not what it was doing when it was last heard.
    public var isLive: Bool { state == .on && report != nil }
}

/// What a computer says about itself. Everything is optional: each system measures what it can.
public struct MachineReport: Decodable, Equatable, Sendable {
    public struct CPU: Decodable, Equatable, Sendable {
        public let name: String?
        public let load: Double?
        public let temp: Double?
    }

    public struct GPU: Decodable, Equatable, Sendable {
        public let name: String?
        public let load: Double?
        public let temp: Double?
        public let watts: Double?
        public let used: Double?
        public let total: Double?
    }

    public struct Memory: Decodable, Equatable, Sendable {
        public let used: Double
        public let total: Double
    }

    public struct Disk: Decodable, Equatable, Sendable {
        public let name: String
        public let mount: String
        public let used: Double
        public let total: Double
    }

    public struct Network: Decodable, Equatable, Sendable {
        public let ip: String?
        public let tailscale: String?
        public let down: Double?
        public let up: Double?
    }

    public struct Battery: Decodable, Equatable, Sendable {
        public let level: Double
        public let charging: Bool
    }

    public struct Process: Decodable, Equatable, Sendable {
        public let name: String
        public let count: Double
        public let cpu: Double
        public let memory: Double
    }

    public struct Mode: Decodable, Equatable, Sendable {
        public let name: String
        public let user: String?
        public let since: Double?

        public var isRemote: Bool { name == "remote" }
    }

    public struct Use: Decodable, Equatable, Sendable {
        /// Who's signed in at the screen.
        public let screen: String?
        public let loginScreen: Bool?
        /// Where each open SSH connection comes from.
        public let ssh: [String]?
        public let streaming: Bool?
    }

    public let os: String?
    public let kind: String?
    public let version: String?
    public let cpu: CPU?
    public let gpu: GPU?
    public let memory: Memory?
    public let disks: [Disk]?
    public let network: Network?
    public let battery: Battery?
    public let undervoltage: Bool?
    public let processes: [Process]?
    public let mode: Mode?
    public let use: Use?
}

// MARK: - What needs a look (the same limits as the web's `machines.js`)

extension Machine {
    public enum Heat: Sendable { case normal, hot, tooHot }
    public enum Part: Sendable { case cpu, gpu }

    public static func heat(_ temp: Double?, _ part: Part = .cpu) -> Heat {
        guard let temp else { return .normal }
        if temp >= (part == .cpu ? 90 : 83) { return .tooHot }
        return temp >= 80 ? .hot : .normal
    }

    /// How full something is, 0 to 100.
    public static func share(used: Double?, total: Double?) -> Double {
        guard let used, let total, total > 0 else { return 0 }
        return min(100, max(0, used / total * 100))
    }

    public var troubles: [String] {
        guard isLive, let report else { return [] }
        var list: [String] = []
        if report.undervoltage == true { list.append("Its power supply isn’t giving enough voltage.") }
        if let temp = report.cpu?.temp, Self.heat(temp) == .tooHot { list.append("The processor is at \(Int(temp.rounded())) °C.") }
        if let temp = report.gpu?.temp, Self.heat(temp, .gpu) == .tooHot { list.append("The graphics card is at \(Int(temp.rounded())) °C.") }
        for disk in report.disks ?? [] {
            let share = Self.share(used: disk.used, total: disk.total)
            if share >= 90 { list.append("\(disk.mount) is \(Int(share.rounded()))% full.") }
        }
        return list
    }
}
