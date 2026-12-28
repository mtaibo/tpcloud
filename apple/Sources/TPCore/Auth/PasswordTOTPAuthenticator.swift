import Foundation

public struct PasswordTOTPAuthenticator: Sendable {
    public struct LoginOutcome: Decodable, Sendable {
        public let totpRequired: Bool
        /// The account has no second factor yet, and has to set one up before it gets in.
        public var enroll: Bool? = nil
    }

    private struct LoginRequest: Encodable {
        let email: String
        let password: String
    }

    private struct TOTPRequest: Encodable {
        let code: String
    }

    private struct StatusResponse: Decodable {
        let status: String
    }

    private let client: HTTPClient

    public init(client: HTTPClient) {
        self.client = client
    }

    public func login(email: String, password: String) async throws -> LoginOutcome {
        try await client.post("/auth/password/login", body: LoginRequest(email: email, password: password))
    }

    public func verifyTOTP(code: String) async throws {
        let _: StatusResponse = try await client.post("/auth/password/totp/verify", body: TOTPRequest(code: code))
    }

    /// Setting up two-step verification as part of a first password sign-in.
    public func beginEnrollment() async throws -> CloudAccountClient.TOTPSetup {
        try await client.post("/auth/password/totp/enroll/begin")
    }

    public func completeEnrollment(code: String) async throws {
        let _: StatusResponse = try await client.post("/auth/password/totp/enroll/complete", body: TOTPRequest(code: code))
    }

    public func currentProfile() async throws -> UserProfile {
        try await client.get("/auth/passkey/me")
    }

    /// A sign-in approved in a browser, where passkeys work (the web's QR sign-in, as the
    /// `tpcloud` command does it): the page to approve it at, and a cookie kept for the polls.
    public struct BrowserSignIn: Decodable, Sendable {
        public let id: String
        public let url: URL
    }

    public func startBrowserSignIn() async throws -> BrowserSignIn {
        try await client.post("/auth/qr/start")
    }

    /// pending, scanned, approved (the session token comes with it), denied or expired.
    public func browserSignInStatus() async throws -> String {
        let answer: StatusResponse = try await client.get("/auth/qr/poll")
        return answer.status
    }

    public func logout() async throws {
        try await client.post("/auth/passkey/logout")
    }
}
