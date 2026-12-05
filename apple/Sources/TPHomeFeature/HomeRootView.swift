import SwiftUI
import TPUI

public struct HomeRootView: View {
    @ObservedObject var store: HomeStore
    let isAdmin: Bool
    @AppStorage("home.section") private var section: Section = .blueprint

    private enum Section: String, CaseIterable, Hashable {
        case blueprint, lights, blinds

        var title: String {
            switch self {
            case .blueprint: return "Blueprint"
            case .lights: return "Lights"
            case .blinds: return "Blinds"
            }
        }

        var systemImage: String {
            switch self {
            case .blueprint: return "map"
            case .lights: return "lightbulb"
            case .blinds: return "blinds.horizontal.open"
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
                case .blinds: BlindsSectionView(store: store)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Color.black.ignoresSafeArea())
            .safeAreaInset(edge: .top) {
                if let loadError = store.loadError {
                    LoadErrorBanner(message: loadError) {
                        Task { await store.refresh() }
                    }
                }
            }
            .navigationTitle(section == .blueprint ? "" : section.title)
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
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

                        let turnable = store.turnableLitLights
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
                            Task { await store.refresh() }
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
