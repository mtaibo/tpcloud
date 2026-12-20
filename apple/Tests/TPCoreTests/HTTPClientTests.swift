import Foundation
import Testing
@testable import TPCore

extension TPCoreTestsRoot {

@Suite struct HTTPClientTests {
    @Test func decodesSuccessfulResponse() async throws {
        StubURLProtocol.handler = { request in
            jsonResponse(request.url!, status: 200, json: #"{"status":"ok"}"#)
        }
        let client = HTTPClient(baseURL: URL(string: "https://example.invalid")!, session: makeStubSession())

        struct StatusResponse: Decodable { let status: String }
        let result: StatusResponse = try await client.get("/ping")

        #expect(result.status == "ok")
    }

    @Test func mapsServerErrorDetail() async throws {
        StubURLProtocol.handler = { request in
            jsonResponse(request.url!, status: 401, json: #"{"detail":"Credenciales inválidas"}"#)
        }
        let client = HTTPClient(baseURL: URL(string: "https://example.invalid")!, session: makeStubSession())

        struct Empty: Decodable {}
        do {
            let _: Empty = try await client.get("/secret")
            Issue.record("expected request to throw")
        } catch let error as APIError {
            #expect(error == .server(status: 401, message: "Credenciales inválidas"))
        }
    }

    @Test func encodesRequestBodyAsSnakeCase() async throws {
        StubURLProtocol.handler = { request in
            let body = try #require(requestBody(request))
            let decoded = try JSONDecoder().decode([String: String].self, from: body)
            #expect(decoded["display_name"] == "Ada")
            return jsonResponse(request.url!, status: 200, json: #"{"status":"ok"}"#)
        }
        let client = HTTPClient(baseURL: URL(string: "https://example.invalid")!, session: makeStubSession())

        struct Body: Encodable { let displayName: String }
        struct StatusResponse: Decodable { let status: String }
        let _: StatusResponse = try await client.post("/profile", body: Body(displayName: "Ada"))
    }

    @Test func confirmsIdentityAndRetriesOnce() async throws {
        let calls = Counter()
        StubURLProtocol.handler = { request in
            calls.add()
            return calls.value == 1
                ? jsonResponse(request.url!, status: 403, json: #"{"detail":"reauth_required"}"#)
                : jsonResponse(request.url!, status: 200, json: #"{"status":"ok"}"#)
        }
        let asked = Counter()
        IdentityConfirmation.setHandler { asked.add(); return true }
        defer { IdentityConfirmation.setHandler(nil) }
        let client = HTTPClient(baseURL: URL(string: "https://example.invalid")!, session: makeStubSession())

        struct StatusResponse: Decodable { let status: String }
        let result: StatusResponse = try await client.post("/api/shares")
        #expect(result.status == "ok" && calls.value == 2 && asked.value == 1)
    }

    @Test func refusedConfirmationDoesNotRetry() async throws {
        let calls = Counter()
        StubURLProtocol.handler = { request in
            calls.add()
            return jsonResponse(request.url!, status: 403, json: #"{"detail":"reauth_required"}"#)
        }
        IdentityConfirmation.setHandler { false }
        defer { IdentityConfirmation.setHandler(nil) }
        let client = HTTPClient(baseURL: URL(string: "https://example.invalid")!, session: makeStubSession())

        struct StatusResponse: Decodable { let status: String }
        do {
            let _: StatusResponse = try await client.post("/api/shares")
            Issue.record("expected request to throw")
        } catch let error as APIError {
            #expect(error == .server(status: 403, message: IdentityConfirmation.notConfirmed))
        }
        #expect(calls.value == 1)
    }
}

final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var count = 0
    var value: Int { lock.withLock { count } }
    func add() { lock.withLock { count += 1 } }
}

}
