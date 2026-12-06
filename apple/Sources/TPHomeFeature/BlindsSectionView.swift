import SwiftUI
import TPCore
import TPUI

struct BlindsSectionView: View {
    @ObservedObject var store: HomeStore
    let isAdmin: Bool
    @State private var inputText: [String: String] = [:]

    private let columns = [GridItem(.adaptive(minimum: 180), spacing: 16)]

    init(store: HomeStore, isAdmin: Bool = false) {
        self.store = store
        self.isAdmin = isAdmin
    }

    var body: some View {
        ScrollView {
            if store.blinds.isEmpty {
                ContentUnavailableView("No blinds available", systemImage: "blinds.horizontal.closed")
                    .padding(.top, 60)
            } else {
                LazyVGrid(columns: columns, spacing: 16) {
                    ForEach(Array(store.blinds.values).sorted(by: { $0.name < $1.name })) { blind in
                        BlindCardView(
                            blind: blind,
                            isAdmin: isAdmin,
                            inputText: Binding(
                                get: { inputText[blind.id] ?? "" },
                                set: { inputText[blind.id] = $0 }
                            ),
                            onUp: { Task { await store.sendUp(blind.id) } },
                            onStop: { Task { await store.sendStop(blind.id) } },
                            onDown: { Task { await store.sendDown(blind.id) } },
                            onSet: { position in Task { await store.sendSet(blind.id, position: position) } }
                        )
                    }
                }
                .padding()
            }
        }
    }
}

private struct BlindCardView: View {
    let blind: Blind
    let isAdmin: Bool
    @Binding var inputText: String
    let onUp: () -> Void
    let onStop: () -> Void
    let onDown: () -> Void
    let onSet: (Int) -> Void

    private var controlsDisabled: Bool { !isOnline || (blind.locked && !isAdmin) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 6) {
                StatusDot(isOnline ? .green : .gray, label: isOnline ? "Online" : "Offline")
                Text(blind.name)
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(1)
                if blind.locked {
                    Image(systemName: "lock.fill")
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(.orange)
                        .accessibilityLabel("Locked")
                }
                Spacer()
                Text("\(blind.state?.position ?? 0)%")
                    .font(.system(.footnote, design: .monospaced).weight(.bold))
            }

            HStack(spacing: 8) {
                BlindSlider(
                    position: blind.state?.position ?? 0,
                    isDisabled: controlsDisabled,
                    onDrag: { _ in },
                    onDragEnd: { onSet($0) }
                )
                .frame(height: 180)

                // Same round Liquid Glass controls as the blueprint's blind card.
                VStack(spacing: 10) {
                    Button(action: onUp) { Image(systemName: "chevron.up").frame(width: 30, height: 30) }
                        .accessibilityLabel("Raise")
                    Button(action: onStop) { Image(systemName: "pause.fill").frame(width: 30, height: 30) }
                        .accessibilityLabel("Stop")
                    Button(action: onDown) { Image(systemName: "chevron.down").frame(width: 30, height: 30) }
                        .accessibilityLabel("Lower")
                }
                .font(.body.weight(.medium))
                .buttonStyle(.glass)
                .buttonBorderShape(.circle)
                .disabled(controlsDisabled)
            }

            HStack(spacing: 8) {
                TextField("0 – 100", text: $inputText)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { commit() }
                    .accessibilityLabel("Blind position")
                    #if os(iOS)
                    .keyboardType(.numberPad)
                    #endif
                Button("Set", action: commit)
                    .buttonStyle(.glass)
                    .disabled(controlsDisabled || Int(inputText) == nil)
                    .accessibilityLabel("Set position")
            }
            .disabled(controlsDisabled)
        }
        .padding(16)
        .background(.fill.tertiary, in: .rect(cornerRadius: 22))
        .opacity(isOnline ? 1 : 0.5)
    }

    private var isOnline: Bool { blind.connection?.online ?? false }

    private func commit() {
        guard let value = Int(inputText) else { return }
        onSet(min(100, max(0, value)))
        inputText = ""
    }
}
