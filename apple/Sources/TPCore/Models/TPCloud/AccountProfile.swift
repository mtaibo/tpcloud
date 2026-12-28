public struct AccountProfile: Decodable, Equatable, Sendable {
    public let id: Int
    public let email: String
    public let displayName: String
    public let isAdmin: Bool
    public let hasPassword: Bool
    public let totpEnabled: Bool
    public let sessions: [AccountSession]
    public var failuresReviewedAt: String? = nil
}

public struct AccountSession: Decodable, Equatable, Sendable, Identifiable {
    /// The session's row id; the session token itself never leaves the server.
    public let id: Int
    public let createdAt: String
    public let expiresAt: String
    public let ipAddress: String?
    public let deviceInfo: String?
    public let location: String?
    public let authMethod: String
    public let current: Bool
    /// The owner's own name for the device.
    public var name: String? = nil
    public var lastSeenAt: String? = nil
    public var device: Device? = nil

    public struct Device: Decodable, Equatable, Sendable {
        /// laptop, computer, phone, tablet…
        public let kind: String?
    }
}

/// Something that happened with the account's sign-ins (`GET /auth/account/activity`).
public struct AccountEvent: Decodable, Equatable, Sendable, Identifiable {
    public let id: Int
    public let at: String
    /// signin, failed, revoked, signout, password_changed, passkey_added…
    public let kind: String
    public let method: String?
    public let detail: String?
    public let ipAddress: String?
    public let location: String?
    public let deviceInfo: String?
}
