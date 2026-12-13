import Foundation

/// One value of a Brain record (the fields a series note declares in its `records:` header).
public enum RecordValue: Codable, Hashable, Sendable {
    case number(Double)
    case integer(Int)
    case text(String)

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .number(let value): try container.encode(value)
        case .integer(let value): try container.encode(value)
        case .text(let value): try container.encode(value)
        }
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let value = try? container.decode(Int.self) {
            self = .integer(value)
        } else if let value = try? container.decode(Double.self) {
            self = .number(value)
        } else {
            self = .text(try container.decode(String.self))
        }
    }

    /// A number rounded to `places` decimals (Health values carry float noise: 88.350000001).
    public static func rounded(_ value: Double, _ places: Int = 2) -> RecordValue {
        let factor = pow(10, Double(places))
        return .number((value * factor).rounded() / factor)
    }
}

/// One entry for a Brain series, keyed by where it came from so sending it again updates it.
public struct HealthRecord: Hashable, Sendable {
    /// The series note, e.g. `me/routine/weight`.
    public var note: String
    /// Unique within the series: a HealthKit sample's UUID, or `day-2026-12-14` for a daily total.
    public var key: String
    /// When it happened: an ISO-8601 time with offset, or a bare date (the server puts it at 12:00).
    public var at: String
    public var data: [String: RecordValue]

    public init(note: String, key: String, at: String, data: [String: RecordValue]) {
        self.note = note
        self.key = key
        self.at = at
        self.data = data
    }

    /// A stable text of what would be sent, to skip entries the server already has as they are.
    public var fingerprint: String {
        let fields = data.keys.sorted().map { name -> String in
            switch data[name]! {
            case .number(let v): "\(name)=\(v)"
            case .integer(let v): "\(name)=\(v)"
            case .text(let v): "\(name)=\(v)"
            }
        }
        return ([at] + fields).joined(separator: ";")
    }
}

/// The Brain series the iPhone's Health data goes to (each note declares its fields).
public enum HealthSeries {
    public static let weight = "me/routine/weight"
    public static let activity = "me/routine/activity"
    public static let workouts = "me/routine/workouts"
    public static let sleep = "me/routine/sleep"
    public static let recovery = "me/routine/recovery"
    /// The label the Brain shows as «by» for everything the app sends.
    public static let source = "HealthKit"

    public static let all = [weight, activity, workouts, sleep, recovery]
}

/// Date formatting for records, always in the phone's time zone.
public enum HealthDates {
    public static func iso(_ date: Date, timeZone: TimeZone = .current) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.timeZone = timeZone
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: date)
    }

    /// `2026-12-14`
    public static func day(_ date: Date, calendar: Calendar = .current) -> String {
        let c = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", c.year!, c.month!, c.day!)
    }

    /// `07:42`
    public static func time(_ date: Date, calendar: Calendar = .current) -> String {
        let c = calendar.dateComponents([.hour, .minute], from: date)
        return String(format: "%02d:%02d", c.hour!, c.minute!)
    }
}

// MARK: - Sleep

/// A sleep sample as HealthKit stores it (`HKCategoryValueSleepAnalysis`), reduced to what the
/// night summary needs. Kept free of HealthKit so the aggregation can be tested anywhere.
public struct SleepSample: Hashable, Sendable {
    public enum Stage: Hashable, Sendable {
        case inBed, awake, unspecified, core, deep, rem

        var isAsleep: Bool { self == .unspecified || self == .core || self == .deep || self == .rem }
        var isStaged: Bool { self == .core || self == .deep || self == .rem }
    }

    public var start: Date
    public var end: Date
    public var stage: Stage

    public init(start: Date, end: Date, stage: Stage) {
        self.start = start
        self.end = end
        self.stage = stage
    }
}

public enum SleepNights {
    /// Asleep stretches closer than this belong to the same sleep (waking up at 4 for a bit).
    static let sessionGap: TimeInterval = 90 * 60

    /// One record per day for the main sleep that ended that day (keyed `night-<day>`, at its
    /// wake-up time), with any other sleep that day (naps) added up as `nap_min`.
    ///
    /// Several sources write overlapping samples (the Watch writes stages, the iPhone writes
    /// «asleep» or «in bed», other apps their own): times are merged, never added twice, and
    /// when the Watch's stages exist they are the ones counted as asleep.
    public static func records(from samples: [SleepSample], calendar: Calendar = .current) -> [HealthRecord] {
        // Sleeps are found from every «asleep» sample, whatever wrote it; then, sleep by sleep,
        // the Watch's stages are what counts when that sleep has them, and plain «asleep»
        // otherwise (a night without the Watch, or recorded by another app).
        let staged = merge(samples.filter { $0.stage.isStaged }.map { ($0.start, $0.end) })
        let unspecified = merge(samples.filter { $0.stage == .unspecified }.map { ($0.start, $0.end) })
        let spans = cluster(merge(samples.filter { $0.stage.isAsleep }.map { ($0.start, $0.end) }))

        let sessions: [[(Date, Date)]] = spans.compactMap { span in
            let window = (span.first!.0, span.last!.1)
            let fromStages = clip(staged, to: window)
            let asleep = fromStages.isEmpty ? clip(unspecified, to: window) : fromStages
            return asleep.isEmpty ? nil : asleep
        }

        var byDay: [String: [[(Date, Date)]]] = [:]
        for session in sessions {
            byDay[HealthDates.day(session.last!.1, calendar: calendar), default: []].append(session)
        }

        return byDay.keys.sorted().compactMap { day in
            let daySessions = byDay[day]!
            let main = daySessions.max { duration($0) < duration($1) }!
            let start = main.first!.0
            let end = main.last!.1
            let naps = daySessions.filter { $0.first!.0 != start }.map(duration).reduce(0, +)

            func minutes(_ stage: SleepSample.Stage) -> Int? {
                let parts = merge(samples.filter { $0.stage == stage }.map { ($0.start, $0.end) })
                let inside = clip(parts, to: (start, end))
                return inside.isEmpty ? nil : Int((total(inside) / 60).rounded())
            }

            var data: [String: RecordValue] = [
                "asleep_min": .integer(Int((duration(main) / 60).rounded())),
                "bedtime": .text(HealthDates.time(start, calendar: calendar)),
                "wake": .text(HealthDates.time(end, calendar: calendar)),
            ]
            // In bed: the «in bed» samples around this sleep, at least as long as the sleep.
            let bedWindow = (start.addingTimeInterval(-3 * 3600), end.addingTimeInterval(3 * 3600))
            let inBed = clip(merge(samples.filter { $0.stage == .inBed }.map { ($0.start, $0.end) }), to: bedWindow)
            if !inBed.isEmpty {
                data["in_bed_min"] = .integer(Int((max(total(inBed), duration(main)) / 60).rounded()))
            }
            if let deep = minutes(.deep) { data["deep_min"] = .integer(deep) }
            if let rem = minutes(.rem) { data["rem_min"] = .integer(rem) }
            if let core = minutes(.core) { data["core_min"] = .integer(core) }
            if let awake = minutes(.awake) { data["awake_min"] = .integer(awake) }
            if naps >= 60 { data["nap_min"] = .integer(Int((naps / 60).rounded())) }

            return HealthRecord(note: HealthSeries.sleep, key: "night-\(day)", at: HealthDates.iso(end), data: data)
        }
    }

    /// Overlapping or touching intervals joined, sorted by start.
    static func merge(_ intervals: [(Date, Date)]) -> [(Date, Date)] {
        var out: [(Date, Date)] = []
        for interval in intervals.filter({ $0.1 > $0.0 }).sorted(by: { $0.0 < $1.0 }) {
            if let last = out.last, interval.0 <= last.1 {
                out[out.count - 1].1 = max(last.1, interval.1)
            } else {
                out.append(interval)
            }
        }
        return out
    }

    /// Merged intervals grouped into sleeps: a gap longer than `sessionGap` starts a new one.
    static func cluster(_ merged: [(Date, Date)]) -> [[(Date, Date)]] {
        var out: [[(Date, Date)]] = []
        for interval in merged {
            if let last = out.last?.last, interval.0.timeIntervalSince(last.1) <= sessionGap {
                out[out.count - 1].append(interval)
            } else {
                out.append([interval])
            }
        }
        return out
    }

    static func clip(_ intervals: [(Date, Date)], to window: (Date, Date)) -> [(Date, Date)] {
        intervals.compactMap { interval in
            let start = max(interval.0, window.0), end = min(interval.1, window.1)
            return end > start ? (start, end) : nil
        }
    }

    /// Time actually asleep in a session (its gaps don't count).
    static func duration(_ session: [(Date, Date)]) -> TimeInterval { total(session) }

    static func total(_ intervals: [(Date, Date)]) -> TimeInterval {
        intervals.reduce(0) { $0 + $1.1.timeIntervalSince($1.0) }
    }
}
