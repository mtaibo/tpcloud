import SwiftUI
import TPCore

/// Lights on the floor plan: warm golden halo when on, dimmed when offline, orange pip when
/// admin-locked. Tap targets live in `BlueprintView.hitTargets` in screen coordinates.
struct LightsLayer: View {
    let lights: [Light]

    private static let onColor = Color(red: 1, green: 0.84, blue: 0.28)

    var body: some View {
        ForEach(lights) { light in
            let online = light.connection?.online == true
            let lit = online && (light.state?.on ?? false)
            ZStack {
                if lit {
                    Circle()
                        .fill(Self.onColor.opacity(0.24))
                        .frame(width: 34, height: 34)
                }
                Circle()
                    .fill(lit ? Self.onColor.opacity(0.28) : Color.white.opacity(0.06))
                    .overlay(
                        Circle()
                            .strokeBorder(
                                lit ? Self.onColor : Color.white.opacity(0.32),
                                lineWidth: lit ? 2.2 : 1.6
                            )
                    )
                    .frame(width: 22, height: 22)
                Circle()
                    .fill(lit ? Self.onColor : Color.gray.opacity(0.8))
                    .frame(width: 6.5, height: 6.5)

                if light.locked {
                    Circle()
                        .fill(Color.orange)
                        .overlay(Circle().strokeBorder(Color.black, lineWidth: 1.2))
                        .frame(width: 7.5, height: 7.5)
                        .offset(x: 8, y: -8)
                }
            }
            .opacity(online ? 1 : 0.35)
            .animation(.easeInOut(duration: 0.25), value: lit)
            .position(x: light.map.x, y: light.map.y)
        }
    }
}
