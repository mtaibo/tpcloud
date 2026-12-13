#if os(iOS)
import Foundation
import HealthKit
import os
import TPCore

/// Sends the iPhone's Health data to the Brain's series (`HealthSeries`): weigh-ins and workouts
/// one by one (anchored queries, keyed by the sample's UUID, deletions mirrored), and daily
/// totals for activity, recovery and sleep (keyed by day, re-sent while the day changes).
///
/// Runs when the app comes to the foreground and, through HealthKit background delivery, when
/// new samples land (only while the phone is unlocked: Health data is protected when locked).
/// Everything sent is remembered by key, so only what changed goes out again; sending is
/// idempotent on the server, so a retry after a failure is always safe.
@MainActor
final class HealthSync: ObservableObject {
    static let shared = HealthSync()

    struct SeriesStatus: Equatable {
        var sent = 0
        var lastSent: Date?
    }

    @Published private(set) var isEnabled: Bool
    @Published private(set) var isSyncing = false
    @Published private(set) var lastSync: Date?
    @Published private(set) var lastError: String?
    @Published private(set) var status: [String: SeriesStatus] = [:]

    private let store = HKHealthStore()
    private let defaults = UserDefaults.standard
    private let log = Logger(subsystem: "com.migueltaibo.tpcloud", category: "health")
    private var observersInstalled = false
    private var running: Task<Void, Never>?
    private var pendingAgain = false
    private lazy var ledger = HealthLedger()

    private static let enabledKey = "health.sync.enabled"
    private static let backfilledKey = "health.sync.backfilled"
    private static let lastSyncKey = "health.sync.last"
    private static let formatKey = "health.sync.format"
    /// Bump when what's sent for existing data changes: the next sync reads the whole history
    /// again and re-sends only the records that now come out different (the server updates
    /// them in place by key). 2: sleep stages chosen night by night; workout place only with distance.
    private static let format = 2
    /// First sync: this much history for daily series (weigh-ins and workouts go back to the start).
    private static let backfillDays = 365
    /// Later syncs: recent days, so late Watch data and corrections still reach the Brain.
    private static let recentDays = 8

    var client = BrainClient(client: HTTPClient(.brain))

    private init() {
        isEnabled = defaults.bool(forKey: Self.enabledKey)
        lastSync = defaults.object(forKey: Self.lastSyncKey) as? Date
        status = ledger.status()
    }

    // MARK: Types

    private static var readTypes: Set<HKObjectType> {
        var types: Set<HKObjectType> = [
            HKQuantityType(.bodyMass),
            HKObjectType.workoutType(),
            HKCategoryType(.sleepAnalysis),
            HKCategoryType(.appleStandHour),
            HKQuantityType(.heartRate),
        ]
        for id in ActivityField.all.map(\.id) + RecoveryField.all.map(\.id) {
            types.insert(HKQuantityType(id))
        }
        for id in WorkoutField.distanceTypes {
            types.insert(HKQuantityType(id))
        }
        return types
    }

    /// Types watched for background delivery, and how often iOS may wake the app for them.
    private static let observed: [(HKSampleType, HKUpdateFrequency)] = [
        (HKQuantityType(.bodyMass), .immediate),
        (HKObjectType.workoutType(), .immediate),
        (HKCategoryType(.sleepAnalysis), .hourly),
        (HKQuantityType(.stepCount), .hourly),
        (HKQuantityType(.restingHeartRate), .hourly),
    ]

    // MARK: Turning it on and off

    /// Asks for read access, turns syncing on and sends the history.
    func enable() async {
        guard HKHealthStore.isHealthDataAvailable() else {
            lastError = "Health data isn't available on this device."
            return
        }
        do {
            try await store.requestAuthorization(toShare: [], read: Self.readTypes)
        } catch {
            lastError = error.localizedDescription
            return
        }
        isEnabled = true
        defaults.set(true, forKey: Self.enabledKey)
        installObservers()
        sync(reason: "enabled")
    }

    func disable() {
        isEnabled = false
        defaults.set(false, forKey: Self.enabledKey)
        for (type, _) in Self.observed {
            store.disableBackgroundDelivery(for: type) { _, _ in }
        }
    }

    /// Called at every launch (foreground or background): background delivery needs its
    /// observer queries installed again each time the app starts.
    func activate() {
        guard isEnabled, HKHealthStore.isHealthDataAvailable() else { return }
        installObservers()
    }

    private func installObservers() {
        guard !observersInstalled else { return }
        observersInstalled = true
        for (type, frequency) in Self.observed {
            let query = HKObserverQuery(sampleType: type, predicate: nil) { [weak self] _, completion, error in
                guard error == nil else { completion(); return }
                Task { @MainActor in
                    guard let self else { completion(); return }
                    await self.syncNow(reason: "observer \(type.identifier)")
                    completion()
                }
            }
            store.execute(query)
            store.enableBackgroundDelivery(for: type, frequency: frequency) { [log] ok, error in
                if !ok { log.error("background delivery \(type.identifier, privacy: .public): \(String(describing: error), privacy: .public)") }
            }
        }
    }

    // MARK: Syncing

    /// Starts a sync unless one is running (then one more runs after it).
    func sync(reason: String) {
        Task { await syncNow(reason: reason) }
    }

    /// Runs a sync and returns when it (or the one already running, plus a follow-up) is done.
    func syncNow(reason: String) async {
        guard isEnabled else { return }
        if let running {
            pendingAgain = true
            await running.value
            return
        }
        let task = Task { await runSyncs(reason: reason) }
        running = task
        await task.value
        running = nil
    }

    private func runSyncs(reason: String) async {
        isSyncing = true
        defer { isSyncing = false }
        repeat {
            pendingAgain = false
            await runOnce(reason: reason)
        } while pendingAgain
    }

    private func runOnce(reason: String) async {
        log.info("sync (\(reason, privacy: .public))")
        if defaults.integer(forKey: Self.formatKey) < Self.format {
            defaults.set(false, forKey: Self.backfilledKey)
            defaults.removeObject(forKey: "health.anchor.workouts")
            defaults.removeObject(forKey: "health.anchor.weight")
            defaults.set(Self.format, forKey: Self.formatKey)
        }
        let backfilled = defaults.bool(forKey: Self.backfilledKey)
        let days = backfilled ? Self.recentDays : Self.backfillDays
        var failures: [String] = []

        func step(_ name: String, _ work: () async throws -> Void) async {
            do { try await work() } catch {
                // Locked phone: Health is unreadable until the next unlock; not an error to show.
                if (error as? HKError)?.code == .errorDatabaseInaccessible { return }
                log.error("\(name, privacy: .public): \(error.localizedDescription, privacy: .public)")
                failures.append("\(name): \(error.localizedDescription)")
            }
        }

        await step("Weight") { try await syncWeight() }
        await step("Workouts") { try await syncWorkouts() }
        await step("Activity") { try await send(try await activityRecords(days: days)) }
        await step("Recovery") { try await send(try await recoveryRecords(days: days)) }
        await step("Sleep") { try await send(try await sleepRecords(days: days)) }

        if failures.isEmpty {
            if !backfilled { defaults.set(true, forKey: Self.backfilledKey) }
            lastError = nil
        } else {
            lastError = failures.joined(separator: "\n")
        }
        lastSync = Date()
        defaults.set(lastSync, forKey: Self.lastSyncKey)
        status = ledger.status()
    }

    /// Sends what changed since it was last sent, a few at a time.
    private func send(_ records: [HealthRecord]) async throws {
        let changed = records.filter { ledger.needsSending($0) }
        guard !changed.isEmpty else { return }
        let client = self.client
        var iterator = changed.makeIterator()
        try await withThrowingTaskGroup(of: HealthRecord.self) { group in
            for _ in 0..<4 {
                guard let record = iterator.next() else { break }
                group.addTask { try await client.logRecord(record, source: HealthSeries.source); return record }
            }
            while let done = try await group.next() {
                ledger.markSent(done)
                if let record = iterator.next() {
                    group.addTask { try await client.logRecord(record, source: HealthSeries.source); return record }
                }
            }
        }
        ledger.save()
    }

    private func delete(note: String, keys: [String]) async throws {
        for key in keys {
            try await client.deleteRecord(note: note, key: key, source: HealthSeries.source)
            ledger.forget(note: note, key: key)
        }
        ledger.save()
    }

    // MARK: Weight and workouts (sample by sample)

    private func syncWeight() async throws {
        try await anchored(HKQuantityType(.bodyMass), anchorKey: "health.anchor.weight") { samples in
            samples.compactMap { $0 as? HKQuantitySample }.map { sample in
                HealthRecord(
                    note: HealthSeries.weight,
                    key: sample.uuid.uuidString,
                    at: HealthDates.iso(sample.startDate),
                    data: ["kg": .rounded(sample.quantity.doubleValue(for: .gramUnit(with: .kilo)))]
                )
            }
        } deleted: { uuids in
            try await self.delete(note: HealthSeries.weight, keys: uuids)
        }
    }

    private func syncWorkouts() async throws {
        try await anchored(HKObjectType.workoutType(), anchorKey: "health.anchor.workouts") { samples in
            samples.compactMap { $0 as? HKWorkout }.map(WorkoutField.record)
        } deleted: { uuids in
            try await self.delete(note: HealthSeries.workouts, keys: uuids)
        }
    }

    /// Reads what's new since the saved anchor, in batches, saving the anchor after each batch
    /// is on the server (a failure leaves it where it was, and the batch is sent again later).
    private func anchored(
        _ type: HKSampleType,
        anchorKey: String,
        records: @escaping ([HKSample]) -> [HealthRecord],
        deleted: @escaping ([String]) async throws -> Void
    ) async throws {
        var anchor = loadAnchor(anchorKey)
        while true {
            let (samples, deletions, newAnchor) = try await anchoredBatch(type, anchor: anchor, limit: 400)
            try await send(records(samples))
            try await deleted(deletions.map(\.uuid.uuidString))
            anchor = newAnchor
            saveAnchor(newAnchor, anchorKey)
            if samples.count + deletions.count < 400 { break }
        }
    }

    private func anchoredBatch(
        _ type: HKSampleType, anchor: HKQueryAnchor?, limit: Int
    ) async throws -> ([HKSample], [HKDeletedObject], HKQueryAnchor?) {
        try await withCheckedThrowingContinuation { continuation in
            let query = HKAnchoredObjectQuery(type: type, predicate: nil, anchor: anchor, limit: limit) { _, samples, deleted, newAnchor, error in
                if let error {
                    continuation.resume(throwing: error)
                } else {
                    continuation.resume(returning: (samples ?? [], deleted ?? [], newAnchor))
                }
            }
            store.execute(query)
        }
    }

    private func loadAnchor(_ key: String) -> HKQueryAnchor? {
        guard let data = defaults.data(forKey: key) else { return nil }
        return try? NSKeyedUnarchiver.unarchivedObject(ofClass: HKQueryAnchor.self, from: data)
    }

    private func saveAnchor(_ anchor: HKQueryAnchor?, _ key: String) {
        guard let anchor, let data = try? NSKeyedArchiver.archivedData(withRootObject: anchor, requiringSecureCoding: true) else { return }
        defaults.set(data, forKey: key)
    }

    // MARK: Daily series

    private func dayRange(_ days: Int) -> (Date, Date) {
        let calendar = Calendar.current
        let start = calendar.date(byAdding: .day, value: -(days - 1), to: calendar.startOfDay(for: Date()))!
        let end = calendar.date(byAdding: .day, value: 1, to: calendar.startOfDay(for: Date()))!
        return (start, end)
    }

    /// One value per day of a quantity: a sum (steps) or an average (resting heart rate).
    private func daily(
        _ id: HKQuantityTypeIdentifier, unit: HKUnit, average: Bool, days: Int
    ) async throws -> [String: Double] {
        let (start, end) = dayRange(days)
        let type = HKQuantityType(id)
        let predicate = HKQuery.predicateForSamples(withStart: start, end: end)
        let collection: HKStatisticsCollection = try await withCheckedThrowingContinuation { continuation in
            let query = HKStatisticsCollectionQuery(
                quantityType: type,
                quantitySamplePredicate: predicate,
                options: average ? .discreteAverage : .cumulativeSum,
                anchorDate: start,
                intervalComponents: DateComponents(day: 1)
            )
            query.initialResultsHandler = { _, result, error in
                if let result {
                    continuation.resume(returning: result)
                } else {
                    continuation.resume(throwing: error ?? HKError(.errorNoData))
                }
            }
            store.execute(query)
        }
        var out: [String: Double] = [:]
        collection.enumerateStatistics(from: start, to: end) { statistics, _ in
            let quantity = average ? statistics.averageQuantity() : statistics.sumQuantity()
            if let value = quantity?.doubleValue(for: unit) {
                out[HealthDates.day(statistics.startDate)] = value
            }
        }
        return out
    }

    private func activityRecords(days: Int) async throws -> [HealthRecord] {
        var byDay: [String: [String: RecordValue]] = [:]
        for field in ActivityField.all {
            // A type the user didn't allow reads as no data; that's fine, the field is optional.
            let values = (try? await daily(field.id, unit: field.unit, average: false, days: days)) ?? [:]
            for (day, value) in values where value > 0 {
                byDay[day, default: [:]][field.name] = field.value(value)
            }
        }
        for (day, hours) in try await standHours(days: days) where hours > 0 {
            byDay[day, default: [:]]["stand_hours"] = .integer(hours)
        }
        return byDay.compactMap { day, data in
            // A day without steps is a day the phone wasn't carried: not worth a record.
            guard data["steps"] != nil else { return nil }
            return HealthRecord(note: HealthSeries.activity, key: "day-\(day)", at: day, data: data)
        }
    }

    private func standHours(days: Int) async throws -> [String: Int] {
        let (start, end) = dayRange(days)
        let samples = try await categorySamples(HKCategoryType(.appleStandHour), start: start, end: end)
        var out: [String: Int] = [:]
        for sample in samples where sample.value == HKCategoryValueAppleStandHour.stood.rawValue {
            out[HealthDates.day(sample.startDate), default: 0] += 1
        }
        return out
    }

    private func recoveryRecords(days: Int) async throws -> [HealthRecord] {
        var byDay: [String: [String: RecordValue]] = [:]
        for field in RecoveryField.all {
            let values = (try? await daily(field.id, unit: field.unit, average: true, days: days)) ?? [:]
            for (day, value) in values {
                byDay[day, default: [:]][field.name] = field.value(value)
            }
        }
        return byDay.map { day, data in
            HealthRecord(note: HealthSeries.recovery, key: "day-\(day)", at: day, data: data)
        }
    }

    private func sleepRecords(days: Int) async throws -> [HealthRecord] {
        let (start, end) = dayRange(days)
        // From the evening before the first day, so that night's sleep is whole.
        let from = start.addingTimeInterval(-12 * 3600)
        let samples = try await categorySamples(HKCategoryType(.sleepAnalysis), start: from, end: end)
        let reduced: [SleepSample] = samples.compactMap { sample in
            guard let value = HKCategoryValueSleepAnalysis(rawValue: sample.value) else { return nil }
            let stage: SleepSample.Stage
            switch value {
            case .inBed: stage = .inBed
            case .awake: stage = .awake
            case .asleepCore: stage = .core
            case .asleepDeep: stage = .deep
            case .asleepREM: stage = .rem
            case .asleepUnspecified: stage = .unspecified
            @unknown default: return nil
            }
            return SleepSample(start: sample.startDate, end: sample.endDate, stage: stage)
        }
        let firstDay = HealthDates.day(start)
        return SleepNights.records(from: reduced).filter { $0.key >= "night-\(firstDay)" }
    }

    private func categorySamples(_ type: HKCategoryType, start: Date, end: Date) async throws -> [HKCategorySample] {
        try await withCheckedThrowingContinuation { continuation in
            let query = HKSampleQuery(
                sampleType: type,
                predicate: HKQuery.predicateForSamples(withStart: start, end: end),
                limit: HKObjectQueryNoLimit,
                sortDescriptors: [NSSortDescriptor(key: HKSampleSortIdentifierStartDate, ascending: true)]
            ) { _, samples, error in
                if let error {
                    continuation.resume(throwing: error)
                } else {
                    continuation.resume(returning: (samples ?? []).compactMap { $0 as? HKCategorySample })
                }
            }
            store.execute(query)
        }
    }
}

// MARK: - Field tables

/// Daily totals in `me/routine/activity`.
private struct ActivityField {
    let name: String
    let id: HKQuantityTypeIdentifier
    let unit: HKUnit
    let value: (Double) -> RecordValue

    static let all: [ActivityField] = [
        .init(name: "steps", id: .stepCount, unit: .count()) { .integer(Int($0.rounded())) },
        .init(name: "active_kcal", id: .activeEnergyBurned, unit: .kilocalorie()) { .integer(Int($0.rounded())) },
        .init(name: "resting_kcal", id: .basalEnergyBurned, unit: .kilocalorie()) { .integer(Int($0.rounded())) },
        .init(name: "exercise_min", id: .appleExerciseTime, unit: .minute()) { .integer(Int($0.rounded())) },
        .init(name: "distance_km", id: .distanceWalkingRunning, unit: .meterUnit(with: .kilo)) { .rounded($0) },
        .init(name: "cycling_km", id: .distanceCycling, unit: .meterUnit(with: .kilo)) { .rounded($0) },
        .init(name: "flights", id: .flightsClimbed, unit: .count()) { .integer(Int($0.rounded())) },
        .init(name: "daylight_min", id: .timeInDaylight, unit: .minute()) { .integer(Int($0.rounded())) },
    ]
}

/// Daily averages in `me/routine/recovery`.
private struct RecoveryField {
    let name: String
    let id: HKQuantityTypeIdentifier
    let unit: HKUnit
    let value: (Double) -> RecordValue

    static let bpm = HKUnit.count().unitDivided(by: .minute())

    static let all: [RecoveryField] = [
        .init(name: "resting_hr", id: .restingHeartRate, unit: bpm) { .integer(Int($0.rounded())) },
        .init(name: "walking_hr", id: .walkingHeartRateAverage, unit: bpm) { .integer(Int($0.rounded())) },
        .init(name: "hrv_ms", id: .heartRateVariabilitySDNN, unit: .secondUnit(with: .milli)) { .rounded($0, 1) },
        .init(name: "vo2max", id: .vo2Max, unit: HKUnit(from: "ml/kg*min")) { .rounded($0, 1) },
        .init(name: "resp_rate", id: .respiratoryRate, unit: bpm) { .rounded($0, 1) },
        .init(name: "spo2_pct", id: .oxygenSaturation, unit: .percent()) { .rounded($0 * 100, 1) },
        .init(name: "wrist_temp_c", id: .appleSleepingWristTemperature, unit: .degreeCelsius()) { .rounded($0, 2) },
    ]
}

/// One workout in `me/routine/workouts`.
private enum WorkoutField {
    static let distanceTypes: [HKQuantityTypeIdentifier] = [
        .distanceWalkingRunning, .distanceCycling, .distanceSwimming,
    ]

    static func record(_ workout: HKWorkout) -> HealthRecord {
        var data: [String: RecordValue] = [
            "type": .text(name(workout.workoutActivityType)),
            "minutes": .integer(Int((workout.duration / 60).rounded())),
            "end": .text(HealthDates.time(workout.endDate)),
        ]
        if let kcal = workout.statistics(for: HKQuantityType(.activeEnergyBurned))?.sumQuantity()?.doubleValue(for: .kilocalorie()) {
            data["kcal"] = .integer(Int(kcal.rounded()))
        }
        let heart = workout.statistics(for: HKQuantityType(.heartRate))
        if let avg = heart?.averageQuantity()?.doubleValue(for: RecoveryField.bpm) {
            data["avg_hr"] = .integer(Int(avg.rounded()))
        }
        if let max = heart?.maximumQuantity()?.doubleValue(for: RecoveryField.bpm) {
            data["max_hr"] = .integer(Int(max.rounded()))
        }
        for id in distanceTypes {
            if let km = workout.statistics(for: HKQuantityType(id))?.sumQuantity()?.doubleValue(for: .meterUnit(with: .kilo)), km > 0 {
                data["distance_km"] = .rounded(km)
                break
            }
        }
        // Indoor/outdoor only means something for workouts that cover distance (the Watch marks
        // a gym session «outdoor» too).
        if data["distance_km"] != nil, let indoor = workout.metadata?[HKMetadataKeyIndoorWorkout] as? Bool {
            data["place"] = .text(indoor ? "indoor" : "outdoor")
        }
        return HealthRecord(
            note: HealthSeries.workouts,
            key: workout.uuid.uuidString,
            at: HealthDates.iso(workout.startDate),
            data: data
        )
    }

    static func name(_ type: HKWorkoutActivityType) -> String {
        switch type {
        case .traditionalStrengthTraining: "strength"
        case .functionalStrengthTraining: "functional strength"
        case .coreTraining: "core"
        case .highIntensityIntervalTraining: "hiit"
        case .cycling: "cycling"
        case .walking: "walking"
        case .running: "running"
        case .hiking: "hiking"
        case .swimming: "swimming"
        case .elliptical: "elliptical"
        case .rowing: "rowing"
        case .stairClimbing, .stairs: "stairs"
        case .flexibility: "flexibility"
        case .yoga: "yoga"
        case .cooldown: "cooldown"
        case .mixedCardio: "cardio"
        case .soccer: "football"
        case .basketball: "basketball"
        case .tennis: "tennis"
        case .dance, .socialDance, .cardioDance: "dance"
        case .preparationAndRecovery: "recovery"
        default: "other (\(type.rawValue))"
        }
    }
}

// MARK: - What was sent

/// Remembers what each key was last sent as, so unchanged records aren't sent again.
/// A file in Application Support; losing it only means sending everything once more.
private struct HealthLedger {
    private var sent: [String: String] = [:]
    private var counts: [String: Int] = [:]
    private var last: [String: Date] = [:]
    private let url: URL

    private struct Stored: Codable {
        var sent: [String: String]
        var counts: [String: Int]
        var last: [String: Date]
    }

    init() {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Health", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        url = dir.appendingPathComponent("sent.json")
        if let data = try? Data(contentsOf: url), let stored = try? JSONDecoder().decode(Stored.self, from: data) {
            sent = stored.sent
            counts = stored.counts
            last = stored.last
        }
    }

    func needsSending(_ record: HealthRecord) -> Bool {
        sent["\(record.note)|\(record.key)"] != record.fingerprint
    }

    mutating func markSent(_ record: HealthRecord) {
        let id = "\(record.note)|\(record.key)"
        if sent[id] == nil { counts[record.note, default: 0] += 1 }
        sent[id] = record.fingerprint
        last[record.note] = Date()
    }

    mutating func forget(note: String, key: String) {
        if sent.removeValue(forKey: "\(note)|\(key)") != nil {
            counts[note] = max(0, counts[note, default: 0] - 1)
        }
    }

    func save() {
        let stored = Stored(sent: sent, counts: counts, last: last)
        if let data = try? JSONEncoder().encode(stored) {
            try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        }
    }

    func status() -> [String: HealthSync.SeriesStatus] {
        Dictionary(uniqueKeysWithValues: HealthSeries.all.map {
            ($0, HealthSync.SeriesStatus(sent: counts[$0] ?? 0, lastSent: last[$0]))
        })
    }
}
#endif
