import SwiftUI
import TPCore

/// A computer's state in plain words and colours, the same as the web's (`web/ui/machines.js`).
extension Machine {
    var symbol: String {
        if host { return "server.rack" }
        return report?.kind == "laptop" ? "laptopcomputer" : "desktopcomputer"
    }

    var stateTint: Color {
        switch state {
        case .on: .green
        case .silent, .restarting, .lost: .orange
        case .asleep: .indigo
        case .off, .new: .gray
        }
    }

    var stateName: String {
        switch state {
        case .on: "On"
        case .off: "Off"
        case .asleep: "Asleep"
        case .restarting: "Restarting"
        case .silent: "On, not reporting"
        case .lost: "Not answering"
        case .new: "Not heard from yet"
        }
    }

    var stateSince: String {
        guard let since else { return "" }
        switch state {
        case .on: return "for \(MachineFormat.span(Date.now.timeIntervalSince1970 - since))"
        case .new, .restarting: return ""
        default: return MachineFormat.ago(since)
        }
    }

    var modeName: String? {
        guard isLive, let mode = report?.mode else { return nil }
        return mode.isRemote ? "Remote mode" : "Local mode"
    }

    struct Usage: Identifiable {
        let symbol: String
        let text: String
        var detail = ""
        var id: String { text }
    }

    /// Who's using it and how, one phrase each.
    var uses: [Usage] {
        guard isLive, let use = report?.use else { return [] }
        var list: [Usage] = []
        if use.streaming == true { list.append(Usage(symbol: "play.display", text: "Streaming with Moonlight")) }
        if let ssh = use.ssh, !ssh.isEmpty {
            list.append(Usage(
                symbol: "terminal",
                text: ssh.count == 1 ? "1 SSH connection" : "\(ssh.count) SSH connections",
                detail: Set(ssh).sorted().joined(separator: ", ")
            ))
        }
        if let screen = use.screen, !screen.isEmpty {
            list.append(Usage(symbol: "person", text: "\(screen) signed in"))
        } else if use.loginScreen == true {
            list.append(Usage(symbol: "lock", text: "At the login screen"))
        }
        return list
    }
}

extension Machine.Heat {
    /// nil when there's nothing to point out.
    var tint: Color? {
        switch self {
        case .normal: nil
        case .hot: .orange
        case .tooHot: .red
        }
    }
}

enum MachineFormat {
    static func span(_ seconds: Double) -> String {
        let s = Int(max(0, seconds))
        if s < 3600 { return "\(s / 60) min" }
        if s < 86400 { return "\(s / 3600) h \(s % 3600 / 60) min" }
        return "\(s / 86400) d \(s % 86400 / 3600) h"
    }

    static func ago(_ time: Double) -> String {
        Date(timeIntervalSince1970: time).formatted(.relative(presentation: .named))
    }

    static func percent(_ value: Double) -> String { "\(Int(value.rounded()))%" }
    static func degrees(_ value: Double) -> String { "\(Int(value.rounded())) °C" }

    private static func gb(_ bytes: Double, digits: Int) -> String {
        (bytes / 1_073_741_824).formatted(.number.precision(.fractionLength(0...digits)))
    }

    static func usage(_ used: Double, of total: Double, digits: Int = 0) -> String {
        "\(gb(used, digits: digits)) of \(gb(total, digits: digits)) GB"
    }

    static func memory(_ bytes: Double) -> String {
        bytes >= 1_073_741_824 ? "\(gb(bytes, digits: 1)) GB" : "\(Int((bytes / 1_048_576).rounded())) MB"
    }

    static func rate(_ bytes: Double?) -> String {
        guard let bytes else { return "–" }
        if bytes >= 1_048_576 {
            return "\((bytes / 1_048_576).formatted(.number.precision(.fractionLength(0...1)))) MB/s"
        }
        return "\(Int((bytes / 1024).rounded())) KB/s"
    }
}
