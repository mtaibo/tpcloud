#if os(iOS)
import SwiftUI
import TPCore

/// More → Health: turns on sending Health data to the Brain and shows what each series got.
struct HealthSyncView: View {
    @ObservedObject private var sync = HealthSync.shared
    @State private var isTurningOn = false

    private static let series: [(note: String, title: String, detail: String, symbol: String, color: Color)] = [
        (HealthSeries.weight, "Weight", "Every weigh-in", "scalemass.fill", .purple),
        (HealthSeries.workouts, "Workouts", "Type, time, calories, heart rate", "figure.strengthtraining.traditional", .green),
        (HealthSeries.sleep, "Sleep", "Bedtime, wake-up, stages, naps", "bed.double.fill", .indigo),
        (HealthSeries.activity, "Activity", "Steps, calories, exercise, stand", "flame.fill", .orange),
        (HealthSeries.recovery, "Recovery", "Resting heart rate, HRV, VO₂ max", "heart.fill", .pink),
    ]

    var body: some View {
        List {
            Section {
                Toggle(isOn: Binding(
                    get: { sync.isEnabled },
                    set: { on in
                        if on {
                            isTurningOn = true
                            Task {
                                await sync.enable()
                                isTurningOn = false
                            }
                        } else {
                            sync.disable()
                        }
                    }
                )) {
                    Label("Send to Brain", systemImage: "brain.head.profile")
                }
                .disabled(isTurningOn)
            } footer: {
                Text("Reads Health and sends each series to your Brain under me/routine. New data goes out when you open the app and, while the iPhone is unlocked, as soon as Health gets it. Deleting a weigh-in or a workout in Health deletes it in the Brain too.")
            }

            if sync.isEnabled {
                Section("Series") {
                    ForEach(Self.series, id: \.note) { series in
                        let status = sync.status[series.note] ?? .init()
                        LabeledContent {
                            VStack(alignment: .trailing, spacing: 2) {
                                Text(status.sent, format: .number)
                                    .monospacedDigit()
                                if let last = status.lastSent {
                                    Text(last, format: .relative(presentation: .named))
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                        } label: {
                            Label {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(series.title)
                                    Text(series.detail)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            } icon: {
                                Image(systemName: series.symbol)
                                    .foregroundStyle(series.color)
                            }
                        }
                    }
                }

                Section {
                    Button {
                        Task { await sync.syncNow(reason: "manual") }
                    } label: {
                        HStack {
                            Text("Sync Now")
                            Spacer()
                            if sync.isSyncing {
                                ProgressView()
                            }
                        }
                    }
                    .disabled(sync.isSyncing)
                } footer: {
                    if let error = sync.lastError {
                        Text(error)
                            .foregroundStyle(.red)
                    } else if let last = sync.lastSync {
                        Text("Last sync \(last, format: .relative(presentation: .named)).")
                    }
                }
            }
        }
        .navigationTitle("Health")
    }
}
#endif
