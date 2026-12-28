import SwiftUI
import TPCore
import TPUI

/// A computer's own screen, pushed from the list.
struct MachineRoute: Hashable {
    let id: String
}

/// Which computers are on, in which mode and how they're doing (admins), like the web's /machines.
public struct MachinesView: View {
    @State private var model: MachinesModel
    @State private var isAdding = false

    public init(client: MachinesClient) {
        _model = State(initialValue: MachinesModel(client: client))
    }

    public var body: some View {
        List {
            if let machines = model.machines {
                if let problem = model.problem {
                    Text(problem).font(.footnote).foregroundStyle(.secondary)
                }
                ForEach(machines) { machine in
                    Section {
                        NavigationLink(value: MachineRoute(id: machine.id)) {
                            MachineSummary(machine: machine)
                        }
                    }
                }
                if !machines.contains(where: { !$0.host }) {
                    Section {
                        Button("Add a Computer", systemImage: "plus") { isAdding = true }
                    } footer: {
                        Text("Your computer tells the server when it turns on, off or changes mode.")
                    }
                }
            }
        }
        .listSectionSpacingCompact()
        .overlay {
            if model.machines == nil {
                if let problem = model.problem {
                    ContentUnavailableView(problem, systemImage: "exclamationmark.triangle")
                } else {
                    ProgressView()
                }
            }
        }
        .navigationTitle("Machines")
        .toolbar {
            Button("Add a Computer", systemImage: "plus") { isAdding = true }
        }
        .sheet(isPresented: $isAdding) { AddMachineSheet() }
        .navigationDestination(for: MachineRoute.self) { route in
            MachineDetailView(model: model, id: route.id)
        }
        .refreshable { await model.load() }
        .followsMachines(model)
    }
}

private struct MachineSummary: View {
    let machine: Machine

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 14) {
                Image(systemName: machine.symbol)
                    .font(.title3)
                    .foregroundStyle(.white)
                    .frame(width: 44, height: 44)
                    .background(machine.isLive ? Color.indigo : .gray, in: .rect(cornerRadius: 12))
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(machine.name).font(.headline)
                    MachineStateLine(machine: machine).font(.subheadline)
                }
            }
            if !doing.isEmpty {
                Text(doing).font(.subheadline).foregroundStyle(.secondary)
            }
            if machine.isLive, let report = machine.report {
                HStack(spacing: 10) {
                    figure("Processor", MachineFormat.percent(report.cpu?.load ?? 0))
                    figure("Memory", MachineFormat.percent(Machine.share(used: report.memory?.used, total: report.memory?.total)))
                    if let temp = report.cpu?.temp {
                        figure("Temperature", MachineFormat.degrees(temp), tint: Machine.heat(temp).tint)
                    }
                }
            }
            ForEach(machine.troubles, id: \.self) { MachineTrouble(text: $0) }
        }
        .padding(.vertical, 6)
        .accessibilityElement(children: .combine)
    }

    private var doing: String {
        ([machine.modeName].compactMap(\.self) + machine.uses.map(\.text)).joined(separator: " · ")
    }

    private func figure(_ title: String, _ value: String, tint: Color? = nil) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .minimumScaleFactor(0.8)
            Text(value)
                .font(.headline.monospacedDigit())
                .foregroundStyle(tint ?? .primary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(10)
        .background(.fill.quaternary, in: .rect(cornerRadius: 12))
    }
}

struct MachineStateLine: View {
    let machine: Machine

    var body: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(machine.stateTint)
                .frame(width: 9, height: 9)
                .accessibilityHidden(true)
            Text(machine.stateName)
            Text(machine.stateSince).foregroundStyle(.secondary)
        }
    }
}

struct MachineTrouble: View {
    let text: String

    var body: some View {
        Label {
            Text(text)
        } icon: {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
        }
        .font(.footnote)
    }
}

/// How to have another computer tracked: the command registers it, so there's nothing to type here.
private struct AddMachineSheet: View {
    private static let command = "tpcloud machines add"

    @Environment(\.dismiss) private var dismiss
    @State private var copied = false

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text(Self.command)
                        .font(.callout.monospaced())
                        .textSelection(.enabled)
                    Button {
                        copyToClipboard(Self.command)
                        copied = true
                    } label: {
                        Label(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc")
                    }
                } header: {
                    Text("On that computer, with TPCloud installed and signed in as an admin, run this in the terminal:")
                        .textCase(nil)
                } footer: {
                    Text("It appears here a few seconds later. For Linux and Mac.")
                }
            }
            .navigationTitle("Add a Computer")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done", systemImage: "checkmark") { dismiss() }
                }
            }
        }
        .presentationDetents([.medium])
    }
}

private struct FollowMachines: ViewModifier {
    let model: MachinesModel
    @Environment(\.scenePhase) private var scenePhase

    func body(content: Content) -> some View {
        content.task(id: scenePhase) {
            guard scenePhase == .active else { return }
            await model.follow()
        }
    }
}

extension View {
    /// Keeps the model up to date while this screen shows and the app is in the foreground.
    func followsMachines(_ model: MachinesModel) -> some View {
        modifier(FollowMachines(model: model))
    }

    fileprivate func listSectionSpacingCompact() -> some View {
        #if os(iOS)
        listSectionSpacing(.compact)
        #else
        self
        #endif
    }
}
