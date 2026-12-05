import SwiftUI
import TPCore

struct ScenesSectionView: View {
    @ObservedObject var store: HomeStore
    let isAdmin: Bool

    @State private var runningSceneId: Int?
    @State private var showingEditor = false
    @State private var editingScene: HomeScene?

    static func sfSymbol(for icon: String) -> String {
        switch icon {
        case "moon": return "moon.fill"
        case "sun": return "sun.max.fill"
        case "power": return "power"
        case "home": return "house.fill"
        case "door-open": return "door.left.hand.open"
        case "lamp": return "lamp.ceiling.fill"
        default: return "sparkles"
        }
    }

    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                if isAdmin {
                    HStack {
                        Spacer()
                        Button {
                            editingScene = nil
                            showingEditor = true
                        } label: {
                            Label("New Scene", systemImage: "plus")
                                .font(.subheadline.weight(.semibold))
                        }
                        .buttonStyle(.glass)
                    }
                    .padding(.horizontal)
                }

                if store.scenes.isEmpty {
                    VStack(spacing: 12) {
                        Image(systemName: "sparkles")
                            .font(.system(size: 40, weight: .light))
                            .foregroundStyle(.secondary)
                        Text("No Scenes Yet")
                            .font(.headline)
                        Text("Create a scene to control multiple lights or blinds at once — or assign it to a 2-second button hold on any switch.")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                            .padding(.horizontal, 24)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 64)
                } else {
                    LazyVStack(spacing: 12) {
                        ForEach(store.scenes) { scene in
                            SceneCard(
                                scene: scene,
                                store: store,
                                isAdmin: isAdmin,
                                isRunning: runningSceneId == scene.id,
                                onRun: {
                                    guard runningSceneId == nil else { return }
                                    runningSceneId = scene.id
                                    Task {
                                        await store.runScene(scene.id)
                                        runningSceneId = nil
                                    }
                                },
                                onEdit: {
                                    editingScene = scene
                                    showingEditor = true
                                }
                            )
                        }
                    }
                    .padding(.horizontal)
                }
            }
            .padding(.vertical)
        }
        .refreshable {
            await store.refresh(silent: true)
        }
        .sheet(isPresented: $showingEditor) {
            SceneEditorSheet(store: store, scene: editingScene)
        }
    }
}

private struct SceneCard: View {
    let scene: HomeScene
    @ObservedObject var store: HomeStore
    let isAdmin: Bool
    let isRunning: Bool
    let onRun: () -> Void
    let onEdit: () -> Void

    var body: some View {
        HStack(spacing: 14) {
            Image(systemName: ScenesSectionView.sfSymbol(for: scene.icon))
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(.white)
                .frame(width: 40, height: 40)
                .background(Color.orange, in: RoundedRectangle(cornerRadius: 12, style: .continuous))

            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(scene.name)
                        .font(.headline)
                        .foregroundStyle(.white)
                    Text("#\(scene.id)")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
                Text(summaryText)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
            .onTapGesture {
                if isAdmin { onEdit() }
            }

            Button(action: onRun) {
                if isRunning {
                    ProgressView()
                        .controlSize(.small)
                } else {
                    Label("Run", systemImage: "play.fill")
                        .font(.subheadline.weight(.semibold))
                }
            }
            .buttonStyle(.glass)
            .disabled(isRunning)
        }
        .padding(14)
        .glassEffect(.regular, in: .rect(cornerRadius: 20))
    }

    private var summaryText: String {
        var parts = scene.actions.prefix(3).map { action -> String in
            switch action.kind {
            case "all_lights":
                return action.op == "off" ? "All lights off" : action.op == "on" ? "All lights on" : "Toggle all lights"
            case "light":
                let name = action.id.flatMap { store.lights[$0]?.name } ?? (action.id ?? "Light")
                return "\(action.op.capitalized) \(name)"
            case "blind":
                let name = action.id.flatMap { store.blinds[$0]?.name } ?? (action.id ?? "Blind")
                if action.op == "set", let v = action.value { return "\(name) \(v)%" }
                return "\(action.op.capitalized) \(name)"
            default:
                return action.op
            }
        }
        if !scene.bindings.isEmpty {
            let btns = scene.bindings.map { "\($0.switchId) B\($0.channel + 1)" }.joined(separator: ", ")
            parts.append("2s: \(btns)")
        }
        return parts.joined(separator: " · ")
    }
}

private struct SceneEditorSheet: View {
    @ObservedObject var store: HomeStore
    let scene: HomeScene?
    @Environment(\.dismiss) private var dismiss

    @State private var name: String = ""
    @State private var icon: String = "moon"
    @State private var actions: [HomeSceneAction] = []
    @State private var saving = false

    private let iconOptions = ["moon", "sun", "power", "home", "door-open", "lamp", "sparkles"]

    private var sortedLights: [Light] {
        store.lights.values.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
    }

    private var sortedBlinds: [Blind] {
        store.blinds.values.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
    }

    private var canSave: Bool {
        !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !actions.isEmpty
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("Details") {
                    TextField("Scene name", text: $name)
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 10) {
                            ForEach(iconOptions, id: \.self) { key in
                                Button {
                                    icon = key
                                } label: {
                                    Image(systemName: ScenesSectionView.sfSymbol(for: key))
                                        .font(.system(size: 16, weight: .semibold))
                                        .foregroundStyle(icon == key ? .white : .secondary)
                                        .frame(width: 36, height: 36)
                                        .background(
                                            icon == key ? Color.orange : Color.white.opacity(0.1),
                                            in: RoundedRectangle(cornerRadius: 10, style: .continuous)
                                        )
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        .padding(.vertical, 4)
                    }
                }

                Section("Actions") {
                    ForEach(actions.indices, id: \.self) { idx in
                        actionRow(index: idx)
                    }
                    .onDelete { offsets in
                        actions.remove(atOffsets: offsets)
                    }

                    Menu {
                        Button("All lights off") {
                            actions.append(HomeSceneAction(kind: "all_lights", op: "off"))
                        }
                        if let firstLight = sortedLights.first {
                            Button("Control a light") {
                                actions.append(HomeSceneAction(kind: "light", id: firstLight.id, op: "off"))
                            }
                        }
                        if let firstBlind = sortedBlinds.first {
                            Button("Control a blind") {
                                actions.append(HomeSceneAction(kind: "blind", id: firstBlind.id, op: "down"))
                            }
                        }
                    } label: {
                        Label("Add Action", systemImage: "plus.circle.fill")
                    }
                }

                if let scene {
                    Section {
                        Button("Delete Scene", role: .destructive) {
                            saving = true
                            Task {
                                let ok = await store.deleteScene(scene.id)
                                saving = false
                                if ok { dismiss() }
                            }
                        }
                        .disabled(saving)
                    }
                }
            }
            .navigationTitle(scene == nil ? "New Scene" : "Edit Scene #\(scene!.id)")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        saving = true
                        let payload = HomeScenePayload(
                            name: name.trimmingCharacters(in: .whitespacesAndNewlines),
                            icon: icon,
                            actions: actions
                        )
                        Task {
                            let ok: Bool
                            if let scene {
                                ok = await store.updateScene(scene.id, payload)
                            } else {
                                ok = await store.createScene(payload)
                            }
                            saving = false
                            if ok { dismiss() }
                        }
                    }
                    .disabled(!canSave || saving)
                }
            }
            .onAppear {
                if let scene {
                    name = scene.name
                    icon = scene.icon
                    actions = scene.actions
                } else if actions.isEmpty {
                    actions = [HomeSceneAction(kind: "all_lights", op: "off")]
                }
            }
        }
        .preferredColorScheme(.dark)
    }

    @ViewBuilder
    private func actionRow(index: Int) -> some View {
        let act = actions[index]
        VStack(alignment: .leading, spacing: 8) {
            if act.kind == "all_lights" {
                HStack {
                    Label("All Lights", systemImage: "power")
                    Spacer()
                    Picker("Action", selection: Binding(
                        get: { actions[index].op },
                        set: { actions[index].op = $0 }
                    )) {
                        Text("Off").tag("off")
                        Text("On").tag("on")
                        Text("Toggle").tag("toggle")
                    }
                    .labelsHidden()
                }
            } else if act.kind == "light" {
                Picker("Light", selection: Binding(
                    get: { actions[index].id ?? sortedLights.first?.id ?? "" },
                    set: { actions[index].id = $0 }
                )) {
                    ForEach(sortedLights) { light in
                        Text(light.name).tag(light.id)
                    }
                }
                Picker("Action", selection: Binding(
                    get: { actions[index].op },
                    set: { actions[index].op = $0 }
                )) {
                    Text("Off").tag("off")
                    Text("On").tag("on")
                    Text("Toggle").tag("toggle")
                }
                .pickerStyle(.segmented)
            } else if act.kind == "blind" {
                Picker("Blind", selection: Binding(
                    get: { actions[index].id ?? sortedBlinds.first?.id ?? "" },
                    set: { actions[index].id = $0 }
                )) {
                    ForEach(sortedBlinds) { blind in
                        Text(blind.name).tag(blind.id)
                    }
                }
                Picker("Action", selection: Binding(
                    get: { actions[index].op },
                    set: { actions[index].op = $0 }
                )) {
                    Text("Open").tag("up")
                    Text("Close").tag("down")
                    Text("Stop").tag("stop")
                }
                .pickerStyle(.segmented)
            }
        }
        .padding(.vertical, 4)
    }
}
