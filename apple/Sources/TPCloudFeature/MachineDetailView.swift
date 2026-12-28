import SwiftUI
import TPCore
import TPUI

/// One computer: its state, who's using it and how it's doing.
struct MachineDetailView: View {
    let model: MachinesModel
    let id: String

    @Environment(\.dismiss) private var dismiss
    @State private var isRenaming = false
    @State private var nameDraft = ""
    @State private var isConfirmingRemoval = false
    @State private var isBusy = false
    @State private var errorMessage: String?

    var body: some View {
        Group {
            if let machine = model.machine(id) {
                content(machine)
            } else {
                ContentUnavailableView(
                    "It’s Not Here",
                    systemImage: "desktopcomputer",
                    description: Text("That computer was removed.")
                )
            }
        }
        .followsMachines(model)
        .errorAlert($errorMessage)
    }

    private func content(_ machine: Machine) -> some View {
        List {
            Section {
                MachineStateLine(machine: machine)
                ForEach(machine.troubles, id: \.self) { MachineTrouble(text: $0) }
            } footer: {
                if let explanation = explanation(machine) { Text(explanation) }
            }
            if let problem = model.problem {
                Text(problem).font(.footnote).foregroundStyle(.secondary)
            }
            now(machine)
            if let report = machine.report {
                performance(report, machine: machine)
                disks(report, machine: machine)
                if machine.isLive { processes(report) }
                details(report, machine: machine)
            }
            if !machine.host { management(machine) }
        }
        .navigationTitle(machine.name)
        .alert("Rename", isPresented: $isRenaming) {
            TextField("Name", text: $nameDraft)
            Button("Cancel", role: .cancel) {}
            Button("Save") { rename(machine) }
        }
    }

    private func explanation(_ machine: Machine) -> String? {
        switch machine.state {
        case .lost: return "It stopped answering without saying goodbye: a power cut, or no network."
        case .silent: return "It’s on, but the program that reports from it has stopped."
        default:
            guard !machine.isLive, machine.report != nil, let seen = machine.seen else { return nil }
            return "Below is what it last said, \(MachineFormat.ago(seen))."
        }
    }

    // MARK: - Sections

    @ViewBuilder
    private func now(_ machine: Machine) -> some View {
        let uses = machine.uses
        if machine.modeName != nil || !uses.isEmpty {
            Section("Now") {
                if let modeName = machine.modeName, let mode = machine.report?.mode {
                    row(modeName, symbol: mode.isRemote ? "network" : "desktopcomputer", detail: [
                        mode.user ?? "",
                        mode.since.map(MachineFormat.ago) ?? "",
                    ].filter { !$0.isEmpty }.joined(separator: " · "))
                }
                ForEach(uses) { row($0.text, symbol: $0.symbol, detail: $0.detail) }
            }
        }
    }

    private func row(_ title: String, symbol: String, detail: String) -> some View {
        Label {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                if !detail.isEmpty {
                    Text(detail).font(.caption).foregroundStyle(.secondary)
                }
            }
        } icon: {
            Image(systemName: symbol)
        }
    }

    private func performance(_ report: MachineReport, machine: Machine) -> some View {
        Section("Performance") {
            if let cpu = report.cpu {
                MachineMeter(
                    "Processor", value: MachineFormat.percent(cpu.load ?? 0), percent: cpu.load ?? 0,
                    temperature: cpu.temp, heat: Machine.heat(cpu.temp), detail: cpu.name ?? ""
                )
            }
            if let gpu = report.gpu {
                MachineMeter(
                    "Graphics", value: MachineFormat.percent(gpu.load ?? 0), percent: gpu.load ?? 0,
                    temperature: gpu.temp, heat: Machine.heat(gpu.temp, .gpu),
                    detail: [gpu.watts.map { "\(Int($0.rounded())) W" } ?? "", gpu.name ?? ""]
                        .filter { !$0.isEmpty }.joined(separator: " · ")
                )
            }
            if let memory = report.memory {
                MachineMeter(
                    "Memory", value: MachineFormat.usage(memory.used, of: memory.total, digits: 1),
                    percent: Machine.share(used: memory.used, total: memory.total)
                )
            }
            if let used = report.gpu?.used, let total = report.gpu?.total, total > 0 {
                MachineMeter(
                    "Graphics Memory", value: MachineFormat.usage(used, of: total, digits: 1),
                    percent: Machine.share(used: used, total: total)
                )
            }
            if let battery = report.battery {
                MachineMeter(
                    "Battery", value: MachineFormat.percent(battery.level), percent: battery.level,
                    detail: battery.charging ? "Charging" : "", tint: battery.level <= 20 ? .red : .green
                )
            }
        }
        .opacity(machine.isLive ? 1 : 0.6)
    }

    @ViewBuilder
    private func disks(_ report: MachineReport, machine: Machine) -> some View {
        if let disks = report.disks, !disks.isEmpty {
            Section("Disks") {
                ForEach(disks, id: \.mount) { disk in
                    MachineMeter(
                        disk.mount == "/" ? "System" : disk.name.isEmpty ? disk.mount : disk.name,
                        value: MachineFormat.usage(disk.used, of: disk.total),
                        percent: Machine.share(used: disk.used, total: disk.total),
                        detail: disk.mount
                    )
                }
            }
            .opacity(machine.isLive ? 1 : 0.6)
        }
    }

    @ViewBuilder
    private func processes(_ report: MachineReport) -> some View {
        if let processes = report.processes, !processes.isEmpty {
            Section("Using It Most") {
                ForEach(processes, id: \.name) { process in
                    HStack(spacing: 8) {
                        Text(process.name).lineLimit(1)
                        if process.count > 1 {
                            Text("×\(Int(process.count))").foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 8)
                        Group {
                            Text(MachineFormat.percent(process.cpu)).frame(minWidth: 48, alignment: .trailing)
                            Text(MachineFormat.memory(process.memory)).frame(minWidth: 72, alignment: .trailing)
                        }
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                        .lineLimit(1)
                    }
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }

    private func details(_ report: MachineReport, machine: Machine) -> some View {
        Section("Details") {
            if let os = report.os, !os.isEmpty { LabeledContent("System", value: os) }
            if machine.isLive, let network = report.network {
                LabeledContent("Network") {
                    Text("↓ \(MachineFormat.rate(network.down))  ↑ \(MachineFormat.rate(network.up))").monospacedDigit()
                }
            }
            if let ip = report.network?.ip, !ip.isEmpty { address("Address at Home", ip) }
            if let ip = report.network?.tailscale, !ip.isEmpty { address("Tailscale", ip) }
            if let version = report.version, !version.isEmpty { LabeledContent("TPCloud", value: version) }
        }
    }

    private func address(_ title: String, _ value: String) -> some View {
        LabeledContent(title) { Text(value).textSelection(.enabled) }
    }

    private func management(_ machine: Machine) -> some View {
        Section {
            Button("Rename") {
                nameDraft = machine.name
                isRenaming = true
            }
            Button("Remove", role: .destructive) { isConfirmingRemoval = true }
                .confirmationDialog("Remove “\(machine.name)”?", isPresented: $isConfirmingRemoval, titleVisibility: .visible) {
                    Button("Remove", role: .destructive) { remove(machine) }
                } message: {
                    Text("It stops being tracked here. Nothing changes on the computer itself.")
                }
        }
        .disabled(isBusy)
    }

    // MARK: - Actions

    private func rename(_ machine: Machine) {
        let name = nameDraft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty, name != machine.name else { return }
        run { try await model.rename(machine, to: name) }
    }

    private func remove(_ machine: Machine) {
        run {
            try await model.remove(machine)
            dismiss()
        }
    }

    private func run(_ action: @escaping () async throws -> Void) {
        isBusy = true
        Task {
            defer { isBusy = false }
            do { try await action() } catch { errorMessage = apiErrorMessage(error) }
        }
    }
}

/// One figure with its bar: how much of something is in use.
private struct MachineMeter: View {
    let title: String
    let value: String
    let percent: Double
    var temperature: Double?
    var heat: Machine.Heat
    var detail: String
    var tint: Color?

    init(
        _ title: String, value: String, percent: Double, temperature: Double? = nil,
        heat: Machine.Heat = .normal, detail: String = "", tint: Color? = nil
    ) {
        self.title = title
        self.value = value
        self.percent = percent
        self.temperature = temperature
        self.heat = heat
        self.detail = detail
        self.tint = tint
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline) {
                Text(title)
                Spacer(minLength: 12)
                Text(value).foregroundStyle(.secondary).monospacedDigit()
            }
            ProgressView(value: min(100, max(0, percent)), total: 100)
                .tint(tint ?? (percent >= 90 ? .red : .blue))
                .accessibilityHidden(true)
            if temperature != nil || !detail.isEmpty {
                HStack(spacing: 5) {
                    if let temperature {
                        Text(MachineFormat.degrees(temperature))
                            .fontWeight(.semibold)
                            .foregroundStyle(heat.tint ?? .secondary)
                    }
                    if temperature != nil, !detail.isEmpty { Text("·") }
                    Text(detail)
                }
                .font(.footnote)
                .foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 4)
        .accessibilityElement(children: .combine)
    }
}
