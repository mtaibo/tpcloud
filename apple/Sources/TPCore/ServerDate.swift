import Foundation

/// The server's dates (ISO 8601, with or without fractions of a second).
public enum ServerDate {
    private static let whole = Date.ISO8601FormatStyle()
    private static let fractional = Date.ISO8601FormatStyle(includingFractionalSeconds: true)

    public static func parse(_ text: String?) -> Date? {
        guard let text else { return nil }
        return (try? fractional.parse(text)) ?? (try? whole.parse(text))
    }
}
