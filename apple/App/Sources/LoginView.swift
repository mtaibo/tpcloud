import SwiftUI
import TPCore

struct LoginView: View {
    @ObservedObject var session: AuthSession
    @ObservedObject var networks: NetworkStore
    @State private var isChoosingNetwork = false

    @State private var email = ""
    @State private var password = ""
    @State private var code = ""
    @State private var errorMessage: String?
    @State private var isLoading = false

    private let credentialStore = LoginCredentialStore()
    @State private var browserSheet = BrowserSignInSheet()
    @State private var browserWait: Task<Void, Never>?

    private enum Field: Hashable { case email, password, code }
    @FocusState private var focusedField: Field?

    var body: some View {
        ScrollView {
            VStack(spacing: 28) {
                header
                Group {
                    if case .totpRequired = session.state {
                        totpStep
                    } else if case .enrollmentRequired = session.state {
                        EnrollmentStep(session: session)
                    } else {
                        passwordStep
                    }
                }
                .frame(maxWidth: 380)
            }
            .padding(24)
            .padding(.top, 60)
            .frame(maxWidth: .infinity)
        }
        .scrollBounceBehavior(.basedOnSize)
        // The number pad has no return key and the email keyboard can cover the button, so
        // dragging the form (or tapping the button) is the way out of the keyboard.
        .scrollDismissesKeyboard(.interactively)
        #if os(macOS)
        .frame(minWidth: 480, minHeight: 480)
        #endif
    }

    private var header: some View {
        VStack(spacing: 12) {
            Image(systemName: "cloud.fill")
                .font(.system(size: 56))
                .foregroundStyle(.tint)
                .accessibilityHidden(true)
            Text("TPCloud")
                .font(.largeTitle.bold())
            Text(subtitle)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
            Button {
                isChoosingNetwork = true
            } label: {
                Label(networks.current?.name ?? "Choose a Network", systemImage: "network")
                    .font(.subheadline.weight(.medium))
            }
            .buttonStyle(.bordered)
            .buttonBorderShape(.capsule)
            .sheet(isPresented: $isChoosingNetwork) {
                NavigationStack {
                    NetworksView(networks: networks)
                        .toolbar {
                            ToolbarItem(placement: .confirmationAction) {
                                Button("Done", systemImage: "checkmark") { isChoosingNetwork = false }
                            }
                        }
                }
            }
        }
    }

    private var subtitle: String {
        switch session.state {
        case .totpRequired: "Enter the 6-digit code from your authenticator app."
        case .enrollmentRequired: "Your account needs two-step verification. Add it to your authenticator app and type the code it shows."
        default: "Sign in to your files, photos and home."
        }
    }

    private var passwordStep: some View {
        VStack(spacing: 12) {
            // `.username`, not `.emailAddress`: AutoFill only pairs a saved login with the
            // password field when the account field is marked as the username.
            TextField("Email", text: $email)
                .textContentType(.username)
                .focused($focusedField, equals: .email)
                .submitLabel(.next)
                .onSubmit { focusedField = .password }
                #if os(iOS)
                .keyboardType(.emailAddress)
                .textInputAutocapitalization(.never)
                #endif
                .autocorrectionDisabled()
                .loginFieldStyle()

            SecureField("Password", text: $password)
                .textContentType(.password)
                .focused($focusedField, equals: .password)
                .submitLabel(.go)
                .onSubmit { Task { await login() } }
                .loginFieldStyle()

            errorText

            primaryButton("Sign In") { await login() }
                .disabled(email.isEmpty || password.isEmpty || isLoading)
                .padding(.top, 8)

            passkeyButton
                .padding(.top, 16)
        }
        .onAppear {
            if email.isEmpty, password.isEmpty, let saved = credentialStore.load() {
                email = saved.email
                password = saved.password
            } else {
                focusedField = .email
            }
        }
    }

    /// Passkeys through the network's own sign-in page (see `BrowserSignInSheet`).
    private var passkeyButton: some View {
        VStack(spacing: 8) {
            if browserWait != nil {
                HStack(spacing: 10) {
                    ProgressView().controlSize(.small)
                    Text("Sign in and approve this device in the page that opened.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                Button("Cancel", role: .cancel) { stopBrowserSignIn() }
                    .buttonStyle(.borderless)
            } else {
                Button {
                    signInInBrowser()
                } label: {
                    Label("Sign In with a Passkey", systemImage: "person.badge.key.fill")
                        .fontWeight(.medium)
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.glass)
                .controlSize(.large)
                .disabled(isLoading || networks.current == nil)
                Text("Opens your network’s sign-in page, where your passkeys work.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
        }
    }

    private func signInInBrowser() {
        errorMessage = nil
        let sheet = browserSheet
        browserWait = Task {
            do {
                try await session.signInInBrowser { url in
                    sheet.show(url) { stopBrowserSignIn() }
                }
            } catch is CancellationError {
            } catch {
                errorMessage = apiErrorMessage(error)
            }
            sheet.close()
            browserWait = nil
        }
    }

    private func stopBrowserSignIn() {
        browserWait?.cancel()
        browserWait = nil
    }

    private var totpStep: some View {
        VStack(spacing: 12) {
            TextField("Verification Code", text: $code)
                .textContentType(.oneTimeCode)
                .focused($focusedField, equals: .code)
                .font(.title2.monospacedDigit())
                .multilineTextAlignment(.center)
                #if os(iOS)
                .keyboardType(.numberPad)
                #endif
                .loginFieldStyle()
                .onChange(of: code) { _, newValue in
                    let digits = String(newValue.filter(\.isNumber).prefix(6))
                    if digits != newValue {
                        code = digits // re-enters onChange with the cleaned value
                    } else if digits.count == 6, !isLoading {
                        // An AutoFilled code arrives all at once, and the number pad has no
                        // return key to submit it — so a full code submits itself.
                        Task { await verify() }
                    }
                }
                .onSubmit { Task { await verify() } }

            errorText

            primaryButton("Continue") { await verify() }
                .disabled(code.count != 6 || isLoading)
                .padding(.top, 8)

            Button("Use a Different Account") {
                errorMessage = nil
                code = ""
                session.cancelTOTP()
            }
            .buttonStyle(.borderless)
            .padding(.top, 4)
        }
        .onAppear { focusedField = .code }
    }

    @ViewBuilder
    private var errorText: some View {
        if let errorMessage {
            Label(errorMessage, systemImage: "exclamationmark.circle.fill")
                .font(.footnote)
                .foregroundStyle(.red)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func primaryButton(_ title: String, action: @escaping () async -> Void) -> some View {
        Button {
            focusedField = nil
            Task { await action() }
        } label: {
            HStack(spacing: 8) {
                if isLoading { ProgressView() }
                Text(title).fontWeight(.semibold)
            }
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(.glassProminent)
        .controlSize(.large)
    }

    private func login() async {
        errorMessage = nil
        isLoading = true
        defer { isLoading = false }
        do {
            try await session.login(email: email, password: password)
            // Reaching here means the server accepted the password, even if 2FA is still pending.
            credentialStore.save(email: email, password: password)
        } catch {
            errorMessage = apiErrorMessage(error)
        }
    }

    private func verify() async {
        errorMessage = nil
        isLoading = true
        defer { isLoading = false }
        do {
            try await session.verifyTOTP(code)
        } catch {
            errorMessage = apiErrorMessage(error)
            code = ""
        }
    }
}

private extension View {
    func loginFieldStyle() -> some View {
        textFieldStyle(.plain)
            .padding(.horizontal, 16)
            .padding(.vertical, 14)
            .background(.fill.tertiary, in: .rect(cornerRadius: 14))
    }
}
