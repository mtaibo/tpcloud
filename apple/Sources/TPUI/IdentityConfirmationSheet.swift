import SwiftUI
import TPCore

/// Asks the person to confirm it's them when the server wants a recent sign-in for a change
/// (`IdentityConfirmation`): a code from their authenticator app, or their password when the
/// account has neither a code nor a passkey. Requests that fail together share one question.
@MainActor
public final class IdentityConfirmationModel: ObservableObject {
    public struct Request: Identifiable {
        public let id = UUID()
        let methods: ReauthMethods
    }

    @Published public var request: Request?
    @Published var input = ""
    @Published var error = ""
    @Published var busy = false

    private let reauth: ReauthClient
    private var waiters: [CheckedContinuation<Bool, Never>] = []

    public init(reauth: ReauthClient = ReauthClient()) {
        self.reauth = reauth
    }

    /// Installs this model as the app's way to confirm (call once, at launch).
    public func install() {
        IdentityConfirmation.setHandler { [weak self] in
            guard let self else { return false }
            return await self.ask()
        }
    }

    func ask() async -> Bool {
        await withCheckedContinuation { continuation in
            waiters.append(continuation)
            guard waiters.count == 1 else { return }
            Task {
                do {
                    let methods = try await reauth.methods()
                    input = ""
                    error = ""
                    request = Request(methods: methods)
                } catch {
                    finish(false)
                }
            }
        }
    }

    func confirm() async {
        guard let request, !input.isEmpty else { return }
        busy = true
        defer { busy = false }
        do {
            if request.methods.totp {
                try await reauth.confirm(code: input)
            } else {
                try await reauth.confirm(password: input)
            }
            finish(true)
        } catch {
            self.error = apiErrorMessage(error)
            input = ""
        }
    }

    func cancel() {
        finish(false)
    }

    private func finish(_ confirmed: Bool) {
        request = nil
        input = ""
        let pending = waiters
        waiters = []
        pending.forEach { $0.resume(returning: confirmed) }
    }
}

struct IdentityConfirmationSheet: View {
    @ObservedObject var model: IdentityConfirmationModel
    let request: IdentityConfirmationModel.Request

    private var canType: Bool { request.methods.totp || request.methods.password }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    if request.methods.totp {
                        TextField("Verification Code", text: $model.input)
                            .textContentType(.oneTimeCode)
                            #if os(iOS)
                            .keyboardType(.numberPad)
                            #endif
                            .onChange(of: model.input) { _, value in
                                let digits = String(value.filter(\.isNumber).prefix(6))
                                if digits != value { model.input = digits }
                                if digits.count == 6 { Task { await model.confirm() } }
                            }
                    } else if request.methods.password {
                        SecureField("Password", text: $model.input)
                            .textContentType(.password)
                            .onSubmit { Task { await model.confirm() } }
                    } else {
                        Text("This account confirms it’s you with a passkey. Make this change on the web.")
                    }
                } footer: {
                    if !model.error.isEmpty {
                        Text(model.error).foregroundStyle(.red)
                    } else if canType {
                        Text(request.methods.totp
                             ? "Enter the code from your authenticator app to make this change."
                             : "Enter your password to make this change.")
                    }
                }
            }
            .navigationTitle("Confirm It’s You")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel", role: .cancel) { model.cancel() }
                }
                if canType {
                    ToolbarItem(placement: .confirmationAction) {
                        if model.busy {
                            ProgressView()
                        } else {
                            Button("Confirm") { Task { await model.confirm() } }
                                .disabled(model.input.isEmpty)
                        }
                    }
                }
            }
        }
        .interactiveDismissDisabled(model.busy)
    }
}

public extension View {
    /// Shows the "confirm it's you" sheet whenever a change needs it (see `IdentityConfirmationModel`).
    func identityConfirmation(_ model: IdentityConfirmationModel) -> some View {
        sheet(item: Binding(get: { model.request }, set: { if $0 == nil, model.request != nil { model.cancel() } })) { request in
            IdentityConfirmationSheet(model: model, request: request)
        }
    }
}
