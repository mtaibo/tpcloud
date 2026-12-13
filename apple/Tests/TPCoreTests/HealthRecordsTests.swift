import Foundation
import Testing
@testable import TPCore

extension TPCoreTestsRoot {
    @Suite struct HealthRecordsTests {
        private let calendar: Calendar = {
            var c = Calendar(identifier: .gregorian)
            c.timeZone = TimeZone(identifier: "Europe/Madrid")!
            return c
        }()

        private func at(_ day: Int, _ hour: Int, _ minute: Int = 0) -> Date {
            calendar.date(from: DateComponents(year: 2026, month: 12, day: day, hour: hour, minute: minute))!
        }

        private func sample(_ start: Date, _ end: Date, _ stage: SleepSample.Stage) -> SleepSample {
            SleepSample(start: start, end: end, stage: stage)
        }

        @Test func watchStagesMakeOneNightKeyedByWakeDay() {
            let samples = [
                sample(at(13, 23, 30), at(14, 7, 40), .inBed),            // iPhone's bedtime schedule
                sample(at(13, 23, 45), at(14, 1, 0), .core),
                sample(at(14, 1, 0), at(14, 2, 30), .deep),
                sample(at(14, 2, 30), at(14, 2, 40), .awake),
                sample(at(14, 2, 40), at(14, 5, 0), .core),
                sample(at(14, 5, 0), at(14, 6, 30), .rem),
                sample(at(14, 6, 30), at(14, 7, 30), .core),
                sample(at(14, 0, 0), at(14, 7, 0), .unspecified),          // another app, overlapping
            ]
            let records = SleepNights.records(from: samples, calendar: calendar)
            #expect(records.count == 1)
            let night = records[0]
            #expect(night.key == "night-2026-12-14")
            #expect(night.note == HealthSeries.sleep)
            // Asleep = stages only (the overlapping «asleep» from another app isn't added on top).
            #expect(night.data["asleep_min"] == .integer(455))   // 23:45–07:30 (465) minus 10 min awake
            #expect(night.data["deep_min"] == .integer(90))
            #expect(night.data["rem_min"] == .integer(90))
            #expect(night.data["core_min"] == .integer(275))
            #expect(night.data["awake_min"] == .integer(10))
            #expect(night.data["in_bed_min"] == .integer(490))
            #expect(night.data["bedtime"] == .text("23:45"))
            #expect(night.data["wake"] == .text("07:30"))
            #expect(night.data["nap_min"] == nil)
        }

        @Test func napIsCountedApartFromTheNight() {
            let samples = [
                sample(at(14, 0, 30), at(14, 7, 30), .unspecified),
                sample(at(14, 16, 0), at(14, 17, 10), .unspecified),
                sample(at(15, 0, 0), at(15, 7, 0), .unspecified),
            ]
            let records = SleepNights.records(from: samples, calendar: calendar)
            #expect(records.map(\.key) == ["night-2026-12-14", "night-2026-12-15"])
            #expect(records[0].data["asleep_min"] == .integer(420))
            #expect(records[0].data["nap_min"] == .integer(70))
            #expect(records[0].data["wake"] == .text("07:30"))
            #expect(records[1].data["asleep_min"] == .integer(420))
        }

        @Test func wakingUpBrieflyKeepsOneSleep() {
            let samples = [
                sample(at(13, 23, 0), at(14, 3, 0), .unspecified),
                sample(at(14, 4, 0), at(14, 7, 0), .unspecified),   // 60 min awake in between
            ]
            let records = SleepNights.records(from: samples, calendar: calendar)
            #expect(records.count == 1)
            #expect(records[0].data["asleep_min"] == .integer(420))
            #expect(records[0].data["bedtime"] == .text("23:00"))
        }

        /// The bug found on the first real sync: one night with Watch stages anywhere in the year
        /// made every night without them (plain «asleep», another app) disappear.
        @Test func nightsWithoutStagesStayWhenOtherNightsHaveThem() {
            let samples = [
                sample(at(13, 23, 30), at(14, 3, 0), .core),
                sample(at(14, 3, 0), at(14, 7, 0), .deep),
                sample(at(15, 0, 0), at(15, 7, 30), .unspecified),
            ]
            let records = SleepNights.records(from: samples, calendar: calendar)
            #expect(records.map(\.key) == ["night-2026-12-14", "night-2026-12-15"])
            #expect(records[0].data["asleep_min"] == .integer(450))
            #expect(records[1].data["asleep_min"] == .integer(450))
            #expect(records[1].data["bedtime"] == .text("00:00"))
            #expect(records[1].data["deep_min"] == nil)
        }

        @Test func fingerprintIgnoresFieldOrderAndSeesChanges() {
            let a = HealthRecord(note: "n", key: "k", at: "2026-12-14", data: ["steps": .integer(10), "active_kcal": .integer(5)])
            var b = HealthRecord(note: "n", key: "k", at: "2026-12-14", data: ["active_kcal": .integer(5), "steps": .integer(10)])
            #expect(a.fingerprint == b.fingerprint)
            b.data["steps"] = .integer(11)
            #expect(a.fingerprint != b.fingerprint)
        }

        @Test func valuesEncodeAsPlainJSON() throws {
            let data = try JSONEncoder().encode(["kg": RecordValue.rounded(88.350000001), "n": .integer(3), "t": .text("strength")])
            let object = try JSONSerialization.jsonObject(with: data) as! [String: Any]
            #expect(object["kg"] as? Double == 88.35)
            #expect(object["n"] as? Int == 3)
            #expect(object["t"] as? String == "strength")
        }
    }
}
