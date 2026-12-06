import SwiftUI
import TPCore
import TPUI

public struct HomeRootView: View {
    @ObservedObject var store: HomeStore
    let isAdmin: Bool
    @AppStorage("home.section") private var section: Section = .blueprint

    private enum Section: String, CaseIterable, Hashable {
        case blueprint, lights, blinds, scenes

        var title: String {
            switch self {
            case .blueprint: return "Blueprint"
            case .lights: return "Lights"
            case .blinds: return "Blinds"
            case .scenes: return "Scenes"
            }
        }

        var systemImage: String {
            switch self {
            case .blueprint: return "map"
            case .lights: return "lightbulb"
            case .blinds: return "blinds.horizontal.open"
            case .scenes: return "sparkles"
            }
        }
    }

    public init(store: HomeStore, isAdmin: Bool = false) {
        self.store = store
        self.isAdmin = isAdmin
    }

    public var body: some View {
        NavigationStack {
            Group {
                switch section {
                case .blueprint: BlueprintView(store: store, isAdmin: isAdmin)
                case .lights: LightsSectionView(store: store, isAdmin: isAdmin)
                case .blinds: BlindsSectionView(store: store, isAdmin: isAdmin)
                case .scenes: ScenesSectionView(store: store, isAdmin: isAdmin)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Color.black.ignoresSafeArea())
            .safeAreaInset(edge: .top) {
                if let loadError = store.loadError {
                    LoadErrorBanner(message: loadError) {
                        Task { await store.refresh(forceMap: true) }
                    }
                }
            }
            .navigationTitle(section == .blueprint ? "" : section.title)
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                if !store.isSocketConnected && store.hasData {
                    ToolbarItem(placement: .automatic) {
                        HStack(spacing: 5) {
                            Circle()
                                .fill(Color.orange)
                                .frame(width: 7, height: 7)
                            Text("Reconnecting")
                                .font(.caption2.weight(.medium))
                                .foregroundStyle(.secondary)
                        }
                        .accessibilityLabel("Reconnecting live updates")
                    }
                }

                let lit = store.onlineLitLights.count
                if lit > 0 && section != .lights {
                    ToolbarItem(placement: .primaryAction) {
                        Button {
                            withAnimation(.snappy) { section = .lights }
                        } label: {
                            HStack(spacing: 4) {
                                Image(systemName: "lightbulb.fill")
                                    .foregroundStyle(Color(red: 1, green: 0.84, blue: 0.25))
                                Text("\(lit)")
                                    .font(.subheadline.weight(.semibold).monospacedDigit())
                            }
                        }
                        .accessibilityLabel("\(lit) lights on")
                    }
                    #if os(iOS)
                    ToolbarSpacer(.fixed, placement: .primaryAction)
                    #endif
                }

                ToolbarItem(placement: .primaryAction) {
                    Menu {
                        Picker("View", selection: $section.animation(.snappy)) {
                            ForEach(Section.allCases, id: \.self) { item in
                                Label(item.title, systemImage: item.systemImage).tag(item)
                            }
                        }

                        if !store.scenes.isEmpty {
                            Divider()
                            Menu {
                                ForEach(store.scenes) { scene in
                                    Button {
                                        Task { await store.runScene(scene.id) }
                                    } label: {
                                        Label(scene.name, systemImage: ScenesSectionView.sfSymbol(for: scene.icon))
                                    }
                                }
                            } label: {
                                Label("Run Scene", systemImage: "sparkles")
                            }
                        }

                        let turnable = store.turnableLitLights(isAdmin: isAdmin)
                        if !turnable.isEmpty {
                            Divider()
                            Button(role: .destructive) {
                                Task { await store.turnOffLights(turnable.map(\.id)) }
                            } label: {
                                Label(
                                    turnable.count == 1 ? "Turn Off 1 Light" : "Turn Off All Lights (\(turnable.count))",
                                    systemImage: "power"
                                )
                            }
                        }

                        Divider()
                        Button {
                            Task { await store.refresh(forceMap: true) }
                        } label: {
                            Label("Refresh", systemImage: "arrow.clockwise")
                        }
                    } label: {
                        Image(systemName: "ellipsis")
                    }
                    .accessibilityLabel("Home Options")
                }
            }
            .errorAlert($store.commandError, title: "Command Failed")
        }
        .task {
            await store.enterHome()
        }
        .onDisappear {
            store.leaveHome()
        }
        // The floor plan is thin white line art designed for a black background.
        .preferredColorScheme(.dark)
    }
}

private struct LoadErrorBanner: View {
    let message: String
    let onRetry: () -> Void

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: "wifi.exclamationmark")
                .foregroundStyle(.orange)
            Text(message)
                .font(.footnote)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button("Retry", action: onRetry)
                .buttonStyle(.glass)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .glassEffect(.regular, in: .rect(cornerRadius: 16))
        .padding(.horizontal)
    }
}
