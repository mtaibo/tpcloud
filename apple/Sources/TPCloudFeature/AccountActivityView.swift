import SwiftUI
import TPCore
import TPUI

/// Every sign-in, failed attempt and signed-out session, newest first, by day.
struct AccountActivityView: View {
    private enum Filter: String, CaseIterable {
        case all = "All", signin = "Sign-ins", failed = "Failed"
    }

    private struct Day: Identifiable {
        let id: Date
        var events: [AccountEvent]
    }

    let accountClient: CloudAccountClient
    let failuresReviewedAt: String?

    @State private var events: [AccountEvent]?
    @State private var filter = Filter.all
    @State private var reviewed = false
    @State private var isAskingAboutFailures = false
    @State private var loadError: String?
    @State private var errorMessage: String?

    var body: some View {
        List {
            if let events {
                let failures = recentFailures(events)
                if !failures.isEmpty {
                    Button {
                        isAskingAboutFailures = true
                    } label: {
                        MachineTrouble(text: failures.count == 1
                            ? "There was 1 failed attempt this week. Tap to say whether it was you."
                            : "There were \(failures.count) failed attempts this week. Tap to say whether it was you.")
                    }
                    .foregroundStyle(.primary)
                }
                Section {
                    Picker("Show", selection: $filter) {
                        ForEach(Filter.allCases, id: \.self) { Text($0.rawValue) }
                    }
                    .pickerStyle(.segmented)
                    .listRowBackground(Color.clear)
                    .listRowInsets(EdgeInsets())
                }
                ForEach(days(events)) { day in
                    Section(day.id.formatted(date: .abbreviated, time: .omitted)) {
                        ForEach(day.events) { row($0) }
                    }
                }
            }
        }
        .overlay {
            if let loadError {
                ContentUnavailableView("Couldn’t Load Activity", systemImage: "exclamationmark.triangle", description: Text(loadError))
            } else if events == nil {
                ProgressView()
            } else if let events, days(events).isEmpty {
                ContentUnavailableView("Nothing Here", systemImage: "clock")
            }
        }
        .navigationTitle("Activity")
        .task { await load() }
        .refreshable { await load() }
        .confirmationDialog("Was it you?", isPresented: $isAskingAboutFailures, titleVisibility: .visible) {
            Button("Yes, It Was Me") { Task { await markReviewed() } }
        } message: {
            Text("If it wasn’t, change your password in Account.")
        }
        .errorAlert($errorMessage)
    }

    private func row(_ event: AccountEvent) -> some View {
        Label {
            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline) {
                    Text(title(event))
                    Spacer(minLength: 8)
                    if let date = ServerDate.parse(event.at) {
                        Text(date.formatted(date: .omitted, time: .shortened))
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }
                Text(subtitle(event)).font(.caption).foregroundStyle(.secondary)
            }
        } icon: {
            icon(event)
        }
        .accessibilityElement(children: .combine)
    }

    private func icon(_ event: AccountEvent) -> some View {
        let (symbol, tint): (String, Color) = switch event.kind {
        case "signin": ("checkmark.circle.fill", .green)
        case "failed": ("exclamationmark.triangle.fill", .red)
        case "revoked": ("xmark.circle.fill", .orange)
        case "signout": ("rectangle.portrait.and.arrow.right", .gray)
        default: ("shield.fill", .blue)
        }
        return Image(systemName: symbol).foregroundStyle(tint)
    }

    private func title(_ event: AccountEvent) -> String {
        switch event.kind {
        case "signin":
            switch event.method {
            case "qr": "Signed in with a QR code"
            case let method?: "Signed in with \(method == "totp" ? "a code" : "a \(method)")"
            case nil: "Signed in"
            }
        case "failed": "Failed attempt"
        case "revoked": "Session signed out"
        case "signout": "Signed out"
        case "password_changed": "Password changed"
        case "passkey_added": "Passkey added"
        case "passkey_removed": "Passkey removed"
        case "totp_enabled": "Two-factor turned on"
        case "totp_disabled": "Two-factor turned off"
        case "reauth": "Confirmed it was you"
        default: event.kind.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    private func subtitle(_ event: AccountEvent) -> String {
        let place = event.location == event.ipAddress ? nil : event.location
        return [event.deviceInfo, place, event.ipAddress]
            .compactMap(\.self).filter { !$0.isEmpty }.joined(separator: " · ")
    }

    private func days(_ events: [AccountEvent]) -> [Day] {
        var days: [Day] = []
        for event in events where filter == .all || event.kind == (filter == .signin ? "signin" : "failed") {
            guard let date = ServerDate.parse(event.at) else { continue }
            let start = Calendar.current.startOfDay(for: date)
            if days.last?.id == start {
                days[days.count - 1].events.append(event)
            } else {
                days.append(Day(id: start, events: [event]))
            }
        }
        return days
    }

    /// This week's failed sign-ins the owner hasn't said were theirs.
    private func recentFailures(_ events: [AccountEvent]) -> [AccountEvent] {
        guard !reviewed else { return [] }
        let since = max(Date.now.addingTimeInterval(-7 * 86400), ServerDate.parse(failuresReviewedAt) ?? .distantPast)
        return events.filter { $0.kind == "failed" && (ServerDate.parse($0.at) ?? .distantPast) > since }
    }

    private func load() async {
        do {
            events = try await accountClient.activity()
            loadError = nil
        } catch {
            if events == nil { loadError = apiErrorMessage(error) } else { errorMessage = apiErrorMessage(error) }
        }
    }

    private func markReviewed() async {
        do {
            try await accountClient.markFailuresReviewed()
            reviewed = true
        } catch {
            errorMessage = apiErrorMessage(error)
        }
    }
}
