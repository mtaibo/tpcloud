import Foundation
import Testing
@testable import TPCore

extension TPCoreTestsRoot {

@Suite struct BrainClientTests {
    private func makeClient() -> BrainClient {
        BrainClient(client: HTTPClient(baseURL: URL(string: "https://example.invalid/brain")!, session: makeStubSession()))
    }

    @Test func decodesDashboardAndCapturesTask() async throws {
        var capturedPath: String?
        StubURLProtocol.handler = { request in
            capturedPath = request.url?.path
            if request.httpMethod == "GET" {
                return jsonResponse(request.url!, status: 200, json: #"""
                {
                    "status": {
                        "owner": "m@example.com",
                        "notes": 42,
                        "commits": 120,
                        "size": 4096,
                        "connections": 3,
                        "pending": 1,
                        "tasks_open": 5,
                        "tasks_inbox": 2
                    },
                    "upcoming": [
                        {"path": "tasks/t1.md", "title": "Submit P3", "due": "2026-12-11", "summary": "Upload zip"}
                    ],
                    "tasks": [
                        {
                            "path": "tasks/t1.md",
                            "title": "Submit P3",
                            "summary": "Upload zip",
                            "state": "todo",
                            "priority": "high",
                            "project": "udc/algoritmos",
                            "project_title": "Algoritmos",
                            "due": "2026-12-11"
                        }
                    ],
                    "tasks_counts": {"todo": 5, "doing": 0, "done": 2, "cancelled": 0, "open": 5, "inbox": 2},
                    "groups": [],
                    "recent": [],
                    "ais": [{"id": "g1", "name": "Claude Code", "kind": "claude-code", "last_used": 1700000000}],
                    "inbox": 1,
                    "me": "Student"
                }
                """#)
            } else {
                return jsonResponse(request.url!, status: 200, json: #"{"path": "tasks/inbox/capture.md"}"#)
            }
        }

        let client = makeClient()
        let dashboard = try await client.dashboard()
        #expect(capturedPath == "/brain/api/dashboard")
        #expect(dashboard.status.notes == 42)
        #expect(dashboard.status.pending == 1)
        #expect(dashboard.tasks.first?.projectTitle == "Algoritmos")

        try await client.captureTask(text: "Remember to test File Provider")
        #expect(capturedPath == "/brain/api/tasks/inbox")
    }
}

}
