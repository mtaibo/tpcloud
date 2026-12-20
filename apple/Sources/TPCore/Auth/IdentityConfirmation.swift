import Foundation

/// How an account can prove who it is again (`GET /auth/reauth/methods`).
public struct ReauthMethods: Decodable, Sendable, Equatable {
    public let passkey: Bool
    public let totp: Bool
    public let password: Bool

    public init(passkey: Bool, totp: Bool, password: Bool) {
        self.passkey = passkey
        self.totp = totp
        self.password = password
    }
}

/// Changes that give lasting access (a share link, a new factor, a password) need their owner to
/// have proved who they are a few minutes ago: the server answers 403 `reauth_required`. The app
/// sets a handler that asks the person (a code, or the password) and answers whether they did;
/// `HTTPClient` then sends the same request once more.
public enum IdentityConfirmation {
    public static let required = "reauth_required"
    public static let notConfirmed = "Not changed: you didn’t confirm it’s you."

    public typealias Handler = @Sendable () async -> Bool

    private static let lock = NSLock()
    nonisolated(unsafe) private static var handler: Handler?

    public static func setHandler(_ newHandler: Handler?) {
        lock.withLock { handler = newHandler }
    }

    static func currentHandler() -> Handler? {
        lock.withLock { handler }
    }
}

/// The step-up calls themselves (`/auth/reauth`).
public struct ReauthClient: Sendable {
    private struct CodeBody: Encodable { let code: String }
    private struct PasswordBody: Encodable { let password: String }
    private struct StatusResponse: Decodable { let status: String }

    private let client: HTTPClient

    public init(client: HTTPClient = HTTPClient(.auth)) {
        self.client = client
    }

    public func methods() async throws -> ReauthMethods {
        try await client.get("/auth/reauth/methods")
    }

    public func confirm(code: String) async throws {
        let _: StatusResponse = try await client.post(
            "/auth/reauth/totp",
            body: CodeBody(code: code.trimmingCharacters(in: .whitespaces))
        )
    }

    public func confirm(password: String) async throws {
        let _: StatusResponse = try await client.post("/auth/reauth/password", body: PasswordBody(password: password))
    }
}
