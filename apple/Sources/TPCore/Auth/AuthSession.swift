import Foundation

@MainActor
public final class AuthSession: ObservableObject {
    public enum State: Equatable, Sendable {
        case checkingSession
        case signedOut
        case totpRequired(email: String)
        /// The password was right, but the account must set up two-step verification to get in.
        case enrollmentRequired(email: String)
        case signedIn(UserProfile)
    }

    @Published public private(set) var state: State = .checkingSession

    private let authenticator: PasswordTOTPAuthenticator
    private let cookieStore: SessionCookieStore

    public init(authenticator: PasswordTOTPAuthenticator, cookieStore: SessionCookieStore = HTTPCookieSessionStore()) {
        self.authenticator = authenticator
        self.cookieStore = cookieStore
        NotificationCenter.default.addObserver(
            forName: .tpSessionExpired,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in
                self?.state = .signedOut
            }
        }
    }

    public convenience init(baseURL: URL, cookieStore: SessionCookieStore = HTTPCookieSessionStore()) {
        self.init(authenticator: PasswordTOTPAuthenticator(client: HTTPClient(baseURL: baseURL)), cookieStore: cookieStore)
    }

    /// Signs in against whichever network is in use.
    public convenience init(cookieStore: SessionCookieStore = HTTPCookieSessionStore()) {
        self.init(authenticator: PasswordTOTPAuthenticator(client: HTTPClient(.auth)), cookieStore: cookieStore)
    }

    /// The app moved to another network: its own session, if it has one.
    public func networkChanged() async {
        state = .checkingSession
        await restoreIfPossible()
    }

    /// Call on app launch: restores a signed-in state from the persisted session cookie, if any, without prompting for credentials.
    public func restoreIfPossible() async {
        guard cookieStore.hasSessionCookie else {
            state = .signedOut
            return
        }
        do {
            state = .signedIn(try await authenticator.currentProfile())
        } catch {
            state = .signedOut
        }
    }

    public func login(email: String, password: String) async throws {
        let outcome = try await authenticator.login(email: email, password: password)
        if outcome.totpRequired, outcome.enroll == true {
            state = .enrollmentRequired(email: email)
        } else if outcome.totpRequired {
            state = .totpRequired(email: email)
        } else {
            state = .signedIn(try await authenticator.currentProfile())
        }
    }

    /// Returns from the TOTP (or its setup) step to the password step without contacting the server, mirroring the web login's "Back" button.
    public func cancelTOTP() {
        state = .signedOut
    }

    public func verifyTOTP(_ code: String) async throws {
        try await authenticator.verifyTOTP(code: code)
        state = .signedIn(try await authenticator.currentProfile())
    }

    /// The secret for the person's authenticator app, during `enrollmentRequired`.
    public func beginEnrollment() async throws -> CloudAccountClient.TOTPSetup {
        try await authenticator.beginEnrollment()
    }

    public func completeEnrollment(_ code: String) async throws {
        try await authenticator.completeEnrollment(code: code)
        state = .signedIn(try await authenticator.currentProfile())
    }

    public enum BrowserSignInError: LocalizedError {
        case denied, expired
        public var errorDescription: String? {
            switch self {
            case .denied: "The sign-in was turned down in the browser."
            case .expired: "The sign-in took too long. Try again."
            }
        }
    }

    /// Signs in through the network's sign-in page, where passkeys work: `show` opens the page
    /// (the person signs in there and approves this device), and this waits for the approval.
    /// Cancelling the task stops waiting.
    public func signInInBrowser(show: @MainActor (URL) -> Void) async throws {
        let request = try await authenticator.startBrowserSignIn()
        show(request.url)
        while true {
            try await Task.sleep(for: .seconds(1.5))
            switch try await authenticator.browserSignInStatus() {
            case "approved":
                state = .signedIn(try await authenticator.currentProfile())
                return
            case "denied": throw BrowserSignInError.denied
            case "expired": throw BrowserSignInError.expired
            default: continue
            }
        }
    }

    public func signOut() async {
        try? await authenticator.logout()
        cookieStore.clear()
        state = .signedOut
    }
}
