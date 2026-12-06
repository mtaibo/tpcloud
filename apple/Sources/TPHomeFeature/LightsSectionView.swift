import SwiftUI
import TPCore
import TPUI
#if os(iOS)
import UIKit
#endif

/// Room-grouped grid of lights (Apple Home-style tiles), mirroring `web/home`'s `LightsSection.vue`.
struct LightsSectionView: View {
    @ObservedObject var store: HomeStore
    let isAdmin: Bool

    @State private var selectedLightID: String?
    @State private var turningOffAll = false

    private let columns = [GridItem(.adaptive(minimum: 156), spacing: 12)]

    private var allLights: [Light] {
        Array(store.lights.values).sorted { $0.id < $1.id }
    }

    private var roomGroups: [LightRoomGroup] {
        HomeRooms.groupLights(allLights, mapConfig: store.mapConfig)
    }

    private var onCount: Int { store.onlineLitLights.count }
    private var offlineCount: Int { allLights.filter { $0.connection?.online != true }.count }

    private var summaryText: String {
        guard !allLights.isEmpty else { return "No lights configured yet." }
        let base: String
        switch onCount {
        case 0: base = "All lights are off"
        case 1: base = "1 light is on"
        default: base = "\(onCount) lights are on"
        }
        if offlineCount > 0 {
            return "\(base) · \(offlineCount) offline"
        }
        return "\(base) · \(allLights.count) \(allLights.count == 1 ? "light" : "lights")"
    }

    var body: some View {
        ZStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    header

                    if allLights.isEmpty {
                        ContentUnavailableView("No lights available", systemImage: "lightbulb.slash")
                            .padding(.top, 40)
                    } else {
                        ForEach(roomGroups) { group in
                            VStack(alignment: .leading, spacing: 10) {
                                HStack(spacing: 8) {
                                    Text(group.name)
                                        .font(.title3.weight(.bold))
                                        .foregroundStyle(.white)
                                    if group.onCount > 0 {
                                        Text("\(group.onCount) on")
                                            .font(.caption.weight(.semibold))
                                            .foregroundStyle(Color(red: 1, green: 0.84, blue: 0.25))
                                            .padding(.horizontal, 8)
                                            .padding(.vertical, 3)
                                            .background(Color(red: 1, green: 0.84, blue: 0.25).opacity(0.18), in: .capsule)
                                    }
                                    Spacer()
                                    let turnable = group.lights.filter { $0.connection?.online == true && $0.state?.on == true && (isAdmin || !$0.locked) }
                                    if group.lights.count > 1 && !turnable.isEmpty {
                                        Button("Turn off") {
                                            Task { await store.turnOffLights(turnable.map(\.id)) }
                                        }
                                        .font(.subheadline.weight(.semibold))
                                    }
                                }
                                .padding(.horizontal, 4)

                                LazyVGrid(columns: columns, spacing: 12) {
                                    ForEach(group.lights) { light in
                                        LightTile(
                                            light: light,
                                            onTap: {
                                                if light.locked && !isAdmin {
                                                    selectedLightID = light.id
                                                } else if light.connection?.online == true {
                                                    #if os(iOS)
                                                    UIImpactFeedbackGenerator(style: .light).impactOccurred()
                                                    #endif
                                                    Task { await store.toggleLight(light.id, isAdmin: isAdmin) }
                                                } else {
                                                    selectedLightID = light.id
                                                }
                                            },
                                            onInspect: {
                                                selectedLightID = light.id
                                            }
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
                .padding(16)
            }
            .refreshable { await store.refresh() }

            if let light = selectedLightID.flatMap({ store.lights[$0] }) {
                Color.black.opacity(0.45)
                    .ignoresSafeArea()
                    .onTapGesture { withAnimation(.smooth(duration: 0.2)) { selectedLightID = nil } }

                LightControlSheet(light: light, store: store, isAdmin: isAdmin) {
                    withAnimation(.smooth(duration: 0.2)) { selectedLightID = nil }
                }
                .transition(.scale(scale: 0.92).combined(with: .opacity))
            }
        }
        .animation(.snappy(duration: 0.25), value: selectedLightID)
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 12) {
            HStack(spacing: 8) {
                Circle()
                    .fill(onCount > 0 ? Color(red: 1, green: 0.84, blue: 0.25) : Color.white.opacity(0.25))
                    .frame(width: 8, height: 8)
                    .shadow(color: onCount > 0 ? Color(red: 1, green: 0.84, blue: 0.25).opacity(0.8) : .clear, radius: 6)
                Text(summaryText)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            let turnable = store.turnableLitLights(isAdmin: isAdmin)
            if !turnable.isEmpty {
                Button {
                    turningOffAll = true
                    Task {
                        await store.turnOffLights(turnable.map(\.id))
                        turningOffAll = false
                    }
                } label: {
                    Label("All Off", systemImage: "power")
                        .font(.footnote.weight(.semibold))
                }
                .buttonStyle(.glass)
                .disabled(turningOffAll)
            }
        }
        .padding(.horizontal, 4)
    }
}

private struct LightTile: View {
    let light: Light
    let onTap: () -> Void
    let onInspect: () -> Void

    private var isOnline: Bool { light.connection?.online == true }
    private var isOn: Bool { isOnline && (light.state?.on == true) }

    private static let yellow = Color(red: 1, green: 0.84, blue: 0.25)
    private static let amber = Color(red: 1, green: 0.68, blue: 0.0)

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(alignment: .top) {
                ZStack(alignment: .bottomTrailing) {
                    Circle()
                        .fill(
                            isOn
                                ? AnyShapeStyle(LinearGradient(colors: [Self.yellow, Self.amber], startPoint: .top, endPoint: .bottom))
                                : AnyShapeStyle(Color.white.opacity(0.1))
                        )
                        .frame(width: 42, height: 42)
                        .shadow(color: isOn ? Self.amber.opacity(0.45) : .clear, radius: 10, y: 3)
                        .overlay {
                            Image(systemName: isOn ? "lightbulb.fill" : "lightbulb")
                                .font(.system(size: 19, weight: .semibold))
                                .foregroundStyle(isOn ? Color(red: 0.23, green: 0.14, blue: 0) : .white.opacity(0.7))
                        }

                    if light.locked {
                        Circle()
                            .fill(Color.orange)
                            .frame(width: 17, height: 17)
                            .overlay {
                                Image(systemName: "lock.fill")
                                    .font(.system(size: 9, weight: .bold))
                                    .foregroundStyle(.white)
                            }
                            .offset(x: 3, y: 3)
                    }
                }

                Spacer()

                Button(action: onInspect) {
                    Image(systemName: "ellipsis")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(.white.opacity(0.75))
                        .frame(width: 28, height: 28)
                        .background(Color.white.opacity(0.1), in: .circle)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("\(light.name) details")
            }

            VStack(alignment: .leading, spacing: 3) {
                Text(light.name)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.white)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)

                Text(statusLabel)
                    .font(.caption.weight(isOn ? .semibold : .regular))
                    .foregroundStyle(isOn ? Self.yellow : (light.locked ? .orange : .secondary))
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background {
            RoundedRectangle(cornerRadius: 22, style: .continuous)
                .fill(
                    isOn
                        ? AnyShapeStyle(LinearGradient(
                            colors: [Self.yellow.opacity(0.24), Self.amber.opacity(0.11)],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        ))
                        : AnyShapeStyle(Color(white: 0.12))
                )
                .overlay {
                    RoundedRectangle(cornerRadius: 22, style: .continuous)
                        .strokeBorder(isOn ? Self.yellow.opacity(0.45) : Color.white.opacity(0.08), lineWidth: 0.8)
                }
        }
        .opacity(isOnline ? 1 : 0.48)
        .contentShape(.rect(cornerRadius: 22))
        .onTapGesture(perform: onTap)
        .onLongPressGesture(perform: onInspect)
        .animation(.easeInOut(duration: 0.25), value: isOn)
    }

    private var statusLabel: String {
        if !isOnline { return "Offline" }
        if light.locked { return isOn ? "On · Locked" : "Off · Locked" }
        return isOn ? "On" : "Off"
    }
}

// MARK: - Room grouping (mirrors `web/home/src/config/rooms.js`)

struct LightRoomGroup: Identifiable {
    var id: String { name }
    let name: String
    let lights: [Light]
    var onCount: Int { lights.filter { $0.connection?.online == true && $0.state?.on == true }.count }
}

enum HomeRooms {
    private static let translations: [String: String] = [
        "Pasillo": "Hall",
        "Cocina": "Kitchen",
        "Salón": "Lounge",
        "Baño": "Bath",
        "Hab.": "Bedroom",
        "Entrada": "Entry",
        "Exterior": "Exterior",
    ]

    static func roomName(for light: Light, mapConfig: MapConfig?) -> String {
        if let mapConfig {
            let x = light.map.x
            let y = light.map.y
            let pad = 16.0
            if let room = mapConfig.rooms.first(where: {
                x >= $0.x - pad && x <= $0.x + $0.w + pad &&
                y >= $0.y - pad && y <= $0.y + $0.h + pad
            }) {
                if let label = mapConfig.labels.first(where: {
                    $0.x >= room.x && $0.x <= room.x + room.w &&
                    $0.y >= room.y && $0.y <= room.y + room.h
                }) {
                    return translations[label.text] ?? label.text
                }
            }
            if let closest = mapConfig.labels.min(by: {
                hypot($0.x - x, $0.y - y) < hypot($1.x - x, $1.y - y)
            }), hypot(closest.x - x, closest.y - y) < 160 {
                return translations[closest.text] ?? closest.text
            }
        }
        let chars = Array(light.id)
        if chars.count >= 3, let zone = Int(String(chars[1...2])) {
            return "Zone \(zone)"
        }
        return "Other"
    }

    static func groupLights(_ lights: [Light], mapConfig: MapConfig?) -> [LightRoomGroup] {
        var order: [String] = []
        var grouped: [String: [Light]] = [:]
        for light in lights {
            let room = roomName(for: light, mapConfig: mapConfig)
            if grouped[room] == nil { order.append(room) }
            grouped[room, default: []].append(light)
        }
        return order.map { name in
            LightRoomGroup(name: name, lights: grouped[name] ?? [])
        }
    }
}
