import SwiftUI
import TPCore
#if os(iOS)
import UIKit
#endif

/// Centered Liquid Glass card for controlling a single light (vertical pill switch, status, and
/// admin lock toggle), matching `BlindControlSheet` and `web/home`'s `LightControl.vue`.
struct LightControlSheet: View {
    let light: Light
    @ObservedObject var store: HomeStore
    let isAdmin: Bool
    let onDismiss: () -> Void

    @State private var busy = false
    @State private var locking = false
    @State private var assigningScene = false

    private var current: Light { store.lights[light.id] ?? light }
    private var isOnline: Bool { current.connection?.online == true }
    private var isOn: Bool { isOnline && (current.state?.on == true) }
    private var isLocked: Bool { current.locked }
    private var controlsDisabled: Bool { isLocked && !isAdmin }

    private var linkedButtons: [SwitchChannelRef] {
        var result: [SwitchChannelRef] = []
        if let master = current.master { result.append(master) }
        if let sats = current.satellites { result.append(contentsOf: sats) }
        return result
    }

    private static let yellowTop = Color(red: 1.0, green: 0.88, blue: 0.40)
    private static let yellowBottom = Color(red: 1.0, green: 0.70, blue: 0.0)

    var body: some View {
        GlassEffectContainer {
            VStack(spacing: 20) {
                HStack(alignment: .center, spacing: 8) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(current.name)
                            .font(.system(size: 17, weight: .semibold))
                            .foregroundStyle(.white)
                            .lineLimit(2)
                        Text(statusText)
                            .font(.caption.weight(.medium))
                            .foregroundStyle(statusColor)
                    }
                    Spacer()
                    Button(action: onDismiss) {
                        Image(systemName: "xmark")
                            .font(.system(size: Self.closeIconFontSize, weight: .medium))
                            .foregroundStyle(.white)
                            .frame(width: Self.closeIconDimension, height: Self.closeIconDimension)
                    }
                    .buttonStyle(.glass)
                    .buttonBorderShape(.circle)
                    .accessibilityLabel("Close")
                }

                if isLocked {
                    Label("Locked by administrator", systemImage: "lock.fill")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.orange)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(.orange.opacity(0.16), in: .capsule)
                }

                // Vertical Apple Home-style pill toggle
                Button {
                    toggle()
                } label: {
                    ZStack {
                        RoundedRectangle(cornerRadius: 34, style: .continuous)
                            .fill(
                                isOn
                                    ? AnyShapeStyle(LinearGradient(colors: [Self.yellowTop, Self.yellowBottom], startPoint: .top, endPoint: .bottom))
                                    : AnyShapeStyle(Color.white.opacity(0.12))
                            )
                            .shadow(color: isOn ? Self.yellowBottom.opacity(0.45) : .clear, radius: 18, y: 6)

                        VStack {
                            if !isOn {
                                Text(isOnline ? "Off" : "Offline")
                                    .font(.caption.weight(.bold))
                                    .foregroundStyle(.white.opacity(0.65))
                                    .padding(.top, 20)
                                Spacer()
                            }

                            Circle()
                                .fill(isOn ? Color.white : Color(white: 0.22))
                                .frame(width: 68, height: 68)
                                .shadow(color: .black.opacity(0.22), radius: 8, y: 3)
                                .overlay {
                                    Image(systemName: isOn ? "lightbulb.fill" : "lightbulb")
                                        .font(.system(size: 26, weight: .semibold))
                                        .foregroundStyle(isOn ? Color(red: 0.90, green: 0.54, blue: 0) : .white.opacity(0.65))
                                }
                                .padding(.vertical, 16)

                            if isOn {
                                Spacer()
                                Text("On")
                                    .font(.caption.weight(.bold))
                                    .foregroundStyle(Color(red: 0.23, green: 0.14, blue: 0))
                                    .padding(.bottom, 20)
                            }
                        }
                    }
                    .frame(width: 112, height: 204)
                    .opacity(isOnline && !controlsDisabled ? 1 : 0.45)
                    .animation(.spring(response: 0.35, dampingFraction: 0.78), value: isOn)
                }
                .buttonStyle(.plain)
                .disabled(!isOnline || controlsDisabled || busy)
                .accessibilityLabel(isOn ? "Turn off \(current.name)" : "Turn on \(current.name)")

                HStack(spacing: 16) {
                    Button {
                        toggle()
                    } label: {
                        Image(systemName: "power")
                            .font(.system(size: Self.controlIconFontSize, weight: .semibold))
                            .foregroundStyle(isOn ? Color(red: 1, green: 0.82, blue: 0.2) : .white)
                            .frame(width: Self.controlIconDimension, height: Self.controlIconDimension)
                    }
                    .buttonStyle(.glass)
                    .buttonBorderShape(.circle)
                    .disabled(!isOnline || controlsDisabled || busy)
                    .accessibilityLabel("Toggle light")

                    if isAdmin {
                        Button {
                            toggleLock()
                        } label: {
                            Image(systemName: isLocked ? "lock.fill" : "lock.open")
                                .font(.system(size: Self.controlIconFontSize, weight: .semibold))
                                .foregroundStyle(isLocked ? .orange : .white)
                                .frame(width: Self.controlIconDimension, height: Self.controlIconDimension)
                        }
                        .buttonStyle(.glass)
                        .buttonBorderShape(.circle)
                        .disabled(locking)
                        .accessibilityLabel(isLocked ? "Unlock light" : "Lock light")

                        if !store.scenes.isEmpty && !linkedButtons.isEmpty {
                            Menu {
                                ForEach(linkedButtons, id: \.self) { ref in
                                    let btnLabel = "\(ref.switchName ?? ref.switchId) · B\(ref.channel + 1)"
                                    Menu(btnLabel) {
                                        Button {
                                            assignScene(nil, to: ref)
                                        } label: {
                                            if ref.sceneId == nil {
                                                Label("None", systemImage: "checkmark")
                                            } else {
                                                Text("None")
                                            }
                                        }
                                        ForEach(store.scenes) { scene in
                                            Button {
                                                assignScene(scene.id, to: ref)
                                            } label: {
                                                if ref.sceneId == scene.id {
                                                    Label("#\(scene.id) \(scene.name)", systemImage: "checkmark")
                                                } else {
                                                    Text("#\(scene.id) \(scene.name)")
                                                }
                                            }
                                        }
                                    }
                                }
                            } label: {
                                Image(systemName: "sparkles")
                                    .font(.system(size: Self.controlIconFontSize, weight: .semibold))
                                    .foregroundStyle(linkedButtons.contains(where: { $0.sceneId != nil }) ? .orange : .white)
                                    .frame(width: Self.controlIconDimension, height: Self.controlIconDimension)
                            }
                            .buttonStyle(.glass)
                            .buttonBorderShape(.circle)
                            .disabled(assigningScene)
                            .accessibilityLabel("Assign 2-second hold scene")
                        }
                    }
                }
            }
            .padding(24)
            .frame(width: 280)
            .glassEffect(.regular, in: .rect(cornerRadius: 28))
        }
    }

    private var statusText: String {
        if !isOnline { return "Offline" }
        if isLocked { return isOn ? "On · Locked" : "Off · Locked" }
        return isOn ? "On" : "Off"
    }

    private var statusColor: Color {
        if !isOnline { return .secondary }
        if isLocked { return .orange }
        return isOn ? Self.yellowTop : .secondary
    }

    private func toggle() {
        guard !busy, isOnline, !controlsDisabled else { return }
        #if os(iOS)
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
        #endif
        busy = true
        Task {
            await store.toggleLight(current.id, isAdmin: isAdmin)
            busy = false
        }
    }

    private func toggleLock() {
        guard !locking else { return }
        locking = true
        Task {
            await store.setLocked(current.id, locked: !isLocked)
            locking = false
        }
    }

    private func assignScene(_ sceneId: Int?, to ref: SwitchChannelRef) {
        guard !assigningScene else { return }
        assigningScene = true
        Task {
            _ = await store.assignScene(sceneId, toSwitch: ref.switchId, channel: ref.channel)
            assigningScene = false
        }
    }

    private static var closeIconDimension: CGFloat {
        #if os(macOS)
        23
        #else
        30
        #endif
    }

    private static var closeIconFontSize: CGFloat {
        #if os(macOS)
        12
        #else
        16
        #endif
    }

    private static var controlIconDimension: CGFloat {
        #if os(macOS)
        34
        #else
        44
        #endif
    }

    private static var controlIconFontSize: CGFloat {
        #if os(macOS)
        14
        #else
        18
        #endif
    }
}
