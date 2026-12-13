import Testing
@testable import TPCore

extension TPCoreTestsRoot {
    /// The guard behind `HomeWebSocketClient.sendPing`: URLSession calling a pong handler twice
    /// resumed a continuation twice and crashed the app (41 reports, Dec 6–13 2026).
    @Suite struct OneShotTests {
        @Test func secondFinishIsIgnored() async {
            let shot = OneShot<Bool>()
            let value = await shot.value {
                #expect(shot.finish(true))
                #expect(!shot.finish(false))
                #expect(!shot.finish(true))
            }
            #expect(value == true)
        }

        @Test func finishBeforeWaitingIsKept() async {
            let shot = OneShot<Int>()
            #expect(shot.finish(7))
            var started = false
            let value = await shot.value { started = true }
            #expect(value == 7)
            #expect(!started)
        }

        @Test func racingCallbacksResumeOnce() async {
            for _ in 0..<200 {
                let shot = OneShot<Int>()
                let value = await shot.value {
                    for i in 0..<8 {
                        Task.detached { shot.finish(i) }
                    }
                }
                #expect((0..<8).contains(value))
            }
        }
    }
}
