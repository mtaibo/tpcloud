import AuthenticationServices
import SwiftUI
import TPCore
import TPUI

/// The owner's computers and the Claude sessions on them (the TPDot module, admins only).
/// Whatever changes a computer is confirmed with the passkey, on TPDot's own page.
public struct DotView: View {
    private let client: DotClient
    private let page: URL

    @State private var computers: [DotComputer]?
    @State private var problem: String?
    @State private var choosing: DotComputer?
    @State private var said: String?
    @State private var errorMessage: String?
    @State private var isBusy = false
    @Environment(\.webAuthenticationSession) private var browser
    @Environment(\.scenePhase) private var scenePhase

    /// `page`: the address the passkeys belong to.
    public init(client: DotClient, page: URL) {
        self.client = client
        self.page = page
    }

    public var body: some View {
        List {
            if let computers {
                if let problem {
                    Text(problem).font(.footnote).foregroundStyle(.secondary)
                }
                ForEach(computers) { section($0) }
            }
        }
        .overlay {
            if computers == nil {
                if let problem {
                    ContentUnavailableView(problem, systemImage: "exclamationmark.triangle")
                } else {
                    ProgressView()
                }
            } else if computers?.isEmpty == true {
                ContentUnavailableView("No Computers Yet", systemImage: "desktopcomputer")
            }
        }
        .navigationTitle("TPDot")
        .refreshable { await load() }
        .task(id: scenePhase) {
            guard scenePhase == .active else { return }
            while !Task.isCancelled {
                await load()
                try? await Task.sleep(for: .seconds(5))
            }
        }
        .sheet(item: $choosing) { computer in
            FolderPicker(computer: computer) { folder in
                choosing = nil
                run(.open, on: computer, session: folder)
            }
        }
        .alert(said ?? "", isPresented: Binding { said != nil } set: { if !$0 { said = nil } }) {
            Button("OK") {}
        }
        .errorAlert($errorMessage)
    }

    private func section(_ computer: DotComputer) -> some View {
        Section {
            Label {
                Text(status(computer))
            } icon: {
                Image(systemName: computer.id.contains("mac") ? "laptopcomputer" : "desktopcomputer")
                    .foregroundStyle(computer.on ? .green : .secondary)
            }
            ForEach(computer.sessions ?? []) { session in
                SessionRow(session: session)
                    .swipeActions { closeButton(session, on: computer) }
                    .contextMenu { closeButton(session, on: computer) }
            }
            Group {
                if computer.can(.open), computer.folders?.isEmpty == false {
                    Button("New Claude Session", systemImage: "plus") { choosing = computer }
                }
                if computer.can(.pickUp), computer.sessions?.contains(where: { $0.where == "background" }) == true {
                    Button("Pick Up Background Sessions", systemImage: "arrow.uturn.up") { run(.pickUp, on: computer) }
                }
                if !computer.on, computer.wakes {
                    Button("Turn On", systemImage: "power") { wake(computer) }
                }
                if computer.can(.off) {
                    Button("Turn Off", systemImage: "power", role: .destructive) { run(.off, on: computer) }
                }
            }
            .disabled(isBusy)
        } header: {
            Text(computer.name)
        } footer: {
            if computer.needsPasskey {
                Text("It only shows its state: it doesn’t trust your passkey yet. Set it up on TPDot’s web page.")
            }
        }
    }

    @ViewBuilder
    private func closeButton(_ session: DotComputer.Session, on computer: DotComputer) -> some View {
        if !session.ref.isEmpty, computer.can(.close) {
            Button("Close", systemImage: "xmark", role: .destructive) { run(.close, on: computer, session: session.ref) }
        }
    }

    private func status(_ computer: DotComputer) -> String {
        if !computer.on { return "Off or out of reach" }
        if let error = computer.error { return error }
        if computer.locked == true { return "On · locked by hand" }
        let info = computer.info ?? [:]
        let facts = [
            info["mode"].map { $0.hasPrefix("remote") ? "Remote mode" : "Local mode" },
            info["game"] == "1" ? "Someone’s playing" : nil,
            info["cpu"].map { "\($0) °C" },
            info["battery"].map { "Battery \($0)%" },
        ].compactMap(\.self)
        return (["On"] + facts).joined(separator: " · ")
    }

    private func load() async {
        do {
            let answer = try await client.computers()
            guard !Task.isCancelled else { return }
            if answer != computers { computers = answer }
            problem = nil
        } catch {
            guard !Task.isCancelled else { return }
            if case .server(404, _) = error as? APIError {
                problem = "TPDot only works with Tailscale on."
            } else {
                problem = "The server isn’t answering. Trying again…"
            }
        }
    }

    private func run(_ action: DotComputer.Action, on computer: DotComputer, session: String? = nil) {
        isBusy = true
        Task {
            defer { isBusy = false }
            do {
                let back = try await browser.authenticate(
                    using: DotClient.page(for: action, on: computer.id, session: session, at: page),
                    callback: .customScheme("tpcloud"),
                    preferredBrowserSession: .shared,
                    additionalHeaderFields: [:]
                )
                let result = DotClient.result(back)
                said = result.said.isEmpty ? (result.ok ? "Done" : "It didn’t work") : result.said
            } catch ASWebAuthenticationSessionError.canceledLogin {
            } catch {
                errorMessage = apiErrorMessage(error)
            }
            await load()
        }
    }

    private func wake(_ computer: DotComputer) {
        isBusy = true
        Task {
            defer { isBusy = false }
            do {
                try await client.wake(computer.id)
                said = "Turning on. It takes about a minute."
            } catch {
                errorMessage = apiErrorMessage(error)
            }
        }
    }
}

private struct SessionRow: View {
    let session: DotComputer.Session

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(session.name.isEmpty ? session.cwd : session.name)
            Text([state, session.cwd].filter { !$0.isEmpty }.joined(separator: " · "))
                .font(.footnote)
                .foregroundStyle(session.asking ? AnyShapeStyle(.orange) : AnyShapeStyle(.secondary))
        }
        .accessibilityElement(children: .combine)
    }

    private var state: String {
        session.asking ? "Waiting for you" : session.busy ? "Working" : "Idle"
    }
}

private struct FolderPicker: View {
    let computer: DotComputer
    let start: (String) -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(computer.folders ?? [], id: \.self) { folder in
                        Button(folder, systemImage: "folder") { start(folder) }
                            .foregroundStyle(.primary)
                    }
                } header: {
                    Text("Claude on \(computer.name)")
                } footer: {
                    Text("You confirm it with your passkey. Then open the Claude app: the session is there, waiting for you.")
                }
            }
            .navigationTitle("New Session")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel", systemImage: "xmark") { dismiss() }
                }
            }
        }
        #if os(macOS)
        .frame(minWidth: 380, minHeight: 420)
        #endif
    }
}
