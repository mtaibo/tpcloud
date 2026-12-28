import Foundation
import Testing
@testable import TPCore

extension TPCoreTestsRoot {

@Suite struct MachinesClientTests {
    private func makeClient() -> MachinesClient {
        MachinesClient(client: HTTPClient(baseURL: URL(string: "https://example.invalid/machines")!, session: makeStubSession()))
    }

    @Test func decodesReportsAndAsksForLiveOnes() async throws {
        StubURLProtocol.handler = { request in
            #expect(request.url?.path == "/machines/api/machines")
            #expect(request.url?.query() == "live=true")
            return jsonResponse(request.url!, status: 200, json: #"""
            [
              {"id": "host", "name": "pi", "host": true, "state": "on", "since": 1700000000.5, "seen": 1700000100, "report": {
                "hostname": "pi", "os": "Debian", "kind": "server", "version": "0.15.1", "booted": 1700000000.5,
                "cpu": {"name": "Cortex-A76", "cores": 4, "load": 12.5, "load1": 0.4, "temp": 91}, "gpu": null,
                "memory": {"used": 2, "total": 8},
                "disks": [{"name": "", "mount": "/", "used": 95, "total": 100}, {"name": "Files", "mount": "/files", "used": 1, "total": 0}],
                "network": {"interface": "eth0", "ip": "10.0.0.2", "tailscale": "", "down": null, "up": 10},
                "battery": null, "undervoltage": true,
                "processes": [{"name": "caddy", "count": 1, "cpu": 0.5, "memory": 1000}],
                "mode": {"name": "remote", "user": "m", "since": 1700000000},
                "use": {"screen": "", "login_screen": true, "ssh": ["10.0.0.3"], "streaming": false}}},
              {"id": "a1", "name": "Mac", "host": false, "state": "hibernating", "since": null, "seen": null, "report": null}
            ]
            """#)
        }

        let machines = try await makeClient().machines(live: true)

        let pi = try #require(machines.first)
        #expect(pi.isLive)
        #expect(pi.report?.use?.loginScreen == true)
        #expect(pi.report?.mode?.isRemote == true)
        #expect(pi.troubles == ["Its power supply isn’t giving enough voltage.", "The processor is at 91 °C.", "/ is 95% full."])
        // A state this app doesn't know yet doesn't lose the whole list.
        #expect(machines.last?.state == .lost)
        #expect(machines.last?.isLive == false)
    }

    @Test func renamesAndRemoves() async throws {
        var calls: [String] = []
        StubURLProtocol.handler = { request in
            calls.append("\(request.httpMethod!) \(request.url!.path)")
            return jsonResponse(request.url!, status: 200, json: request.httpMethod == "PATCH" ? #"{"id":"a1","name":"PC"}"# : #"{"ok":true}"#)
        }

        try await makeClient().rename("a1", to: "PC")
        try await makeClient().remove("a1")

        #expect(calls == ["PATCH /machines/api/machines/a1", "DELETE /machines/api/machines/a1"])
    }

    @Test func modulesDecideWhatShows() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let profile = try decoder.decode(UserProfile.self, from: Data(#"""
        {"email": "a@b.com", "display_name": "A", "is_admin": true, "modules": ["store", "machines"],
         "external_modules": [{"name": "media", "title": "TPMedia", "description": "Films", "icon": "film", "tint": "red", "version": "0.3.1", "path": "/media/", "admin": false}]}
        """#.utf8))
        #expect(profile.has("machines"))
        #expect(!profile.has("home"))

        let old = UserProfile(email: "a@b.com", displayName: "A", isAdmin: true)
        #expect(old.has("home"))
        #expect(!old.has("machines"))

        let server = TPServer(url: URL(string: "https://cloud.example.com")!)
        #expect(profile.externalModules?.first?.url(on: server)?.absoluteString == "https://cloud.example.com/media/")
        #expect(ExternalModule(name: "x", path: "//evil.example/").url(on: server) == nil)
        #expect(ExternalModule(name: "x", path: "https://evil.example/").url(on: server) == nil)
    }

    @Test func readsTheServersDates() {
        #expect(ServerDate.parse("2026-01-01T00:00:00Z") == Date(timeIntervalSince1970: 1_767_225_600))
        #expect(ServerDate.parse("2026-01-01T00:00:00+00:00") == Date(timeIntervalSince1970: 1_767_225_600))
        #expect(ServerDate.parse("2026-01-01T00:00:00.123456+00:00") != nil)
        #expect(ServerDate.parse("soon") == nil)
    }
}

}
