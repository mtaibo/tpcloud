import Foundation
import Testing
@testable import TPCore

extension TPCoreTestsRoot {

@Suite struct DotClientTests {
    private func makeClient() -> DotClient {
        DotClient(client: HTTPClient(baseURL: URL(string: "https://example.invalid/dot")!, session: makeStubSession()))
    }

    @Test func readsTheComputersAndWhatTheyAllow() async throws {
        StubURLProtocol.handler = { request in
            #expect(request.url?.path == "/dot/api/state")
            return jsonResponse(request.url!, status: 200, json: #"""
            {"key": "ssh-ed25519 AAAA", "computers": [
              {"id": "macbook", "name": "MacBook", "on": true, "wakes": false, "locked": false, "passkeys": 1,
               "actions": ["catch", "close", "open"], "folders": ["tpcloud"], "info": {"battery_temp": "21", "cpu": "39"},
               "sessions": [{"name": "Fix", "cwd": "~/x", "where": "tmux", "ref": "crc-1", "sid": "a", "pid": 5, "busy": true, "asking": false, "device": "macbook"}]},
              {"id": "pi", "name": "Pi", "on": true, "wakes": false, "locked": true, "passkeys": 1, "actions": ["open"], "sessions": null},
              {"id": "desktop", "name": "Desktop", "on": false, "wakes": true}
            ]}
            """#)
        }

        let computers = try await makeClient().computers()

        #expect(computers[0].can(.open) && computers[0].can(.pickUp) && !computers[0].can(.off))
        #expect(computers[0].sessions?.first?.ref == "crc-1")
        #expect(computers[0].info?["cpu"] == "39")
        #expect(!computers[1].can(.open), "locked by hand")
        #expect(!computers[2].can(.open) && computers[2].wakes)
    }

    @Test func actionsGoThroughThePageAndBack() throws {
        let page = DotClient.page(for: .open, on: "macbook", session: "my.site", at: URL(string: "https://cloud.example.com")!)
        #expect(page.absoluteString == "https://cloud.example.com/dot/?do=open&computer=macbook&session=my.site")

        let back = DotClient.result(URL(string: "tpcloud://dot?ok=1&said=tpcloud%3A+abierta")!)
        #expect(back.ok && back.said == "tpcloud: abierta")
        #expect(!DotClient.result(URL(string: "tpcloud://dot")!).ok)
    }
}

}
