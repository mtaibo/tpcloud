import Foundation

public struct BrainStatus: Decodable, Equatable, Sendable {
    public let owner: String
    public let notes: Int
    public let commits: Int
    public let size: Int
    public let connections: Int
    public let pending: Int
    public let tasksOpen: Int
    public let tasksInbox: Int
}

public struct BrainTaskItem: Decodable, Identifiable, Equatable, Sendable {
    public var id: String { path }
    public let path: String
    public let title: String
    public let summary: String?
    public let state: String
    public let priority: String
    public let project: String?
    public let projectTitle: String?
    public let due: String?
    public let updated: String?
    public let body: String?
}

public struct BrainTaskInboxItem: Decodable, Identifiable, Equatable, Sendable {
    public var id: String { path }
    public let path: String
    public let title: String
    public let summary: String?
    public let body: String?
    public let created: String?
    public let updated: String?
}

public struct BrainTaskCounts: Decodable, Equatable, Sendable {
    public let todo: Int
    public let doing: Int
    public let done: Int
    public let cancelled: Int
    public let open: Int
    public let inbox: Int
}

public struct BrainTasksResponse: Decodable, Equatable, Sendable {
    public let tasks: [BrainTaskItem]
    public let inbox: [BrainTaskInboxItem]
    public let counts: BrainTaskCounts
}

public struct BrainUpcomingItem: Decodable, Identifiable, Equatable, Sendable {
    public var id: String { path }
    public let path: String
    public let title: String
    public let due: String
    public let summary: String?
    public let type: String?
    public let project: String?
    public let priority: String?
}

public struct BrainGroupSummary: Decodable, Identifiable, Equatable, Sendable {
    public var id: String { path }
    public let kind: String
    public let path: String
    public let title: String
    public let summary: String?
    public let notes: Int
    public let updated: String?
}

public struct BrainCommit: Decodable, Identifiable, Equatable, Sendable {
    public var id: String { rev }
    public let rev: String
    public let author: String?
    public let message: String
    public let time: Double?
}

public struct BrainAIConnection: Decodable, Identifiable, Equatable, Sendable {
    public let id: String
    public let name: String
    public let kind: String
    public let lastUsed: Double?
}

public struct BrainDashboard: Decodable, Equatable, Sendable {
    public let status: BrainStatus
    public let upcoming: [BrainUpcomingItem]
    public let tasks: [BrainTaskItem]
    public let tasksCounts: BrainTaskCounts
    public let groups: [BrainGroupSummary]
    public let recent: [BrainCommit]
    public let ais: [BrainAIConnection]
    public let inbox: Int
    public let me: String?
}

public struct BrainSearchResult: Decodable, Identifiable, Equatable, Sendable {
    public var id: String { path }
    public let path: String
    public let title: String
    public let type: String?
    public let summary: String?
    public let updated: String?
    public let snippet: String?
}

public struct BrainFolderItem: Decodable, Identifiable, Equatable, Sendable {
    public var id: String { path }
    public let path: String
    public let title: String
    public let notes: Int
    public let summary: String?
}

public struct BrainNoteStub: Decodable, Identifiable, Equatable, Sendable {
    public var id: String { path }
    public let path: String
    public let title: String
    public let type: String?
    public let summary: String?
    public let updated: String?
}

public struct BrainBranchListing: Decodable, Equatable, Sendable {
    public let branch: String
    public let folders: [BrainFolderItem]
    public let notes: [BrainNoteStub]
}

public struct BrainLinkRef: Decodable, Identifiable, Equatable, Sendable {
    public var id: String { path }
    public let path: String
    public let title: String
}

public struct BrainNote: Decodable, Equatable, Sendable {
    public let path: String
    public let version: String
    public let title: String
    public let body: String
    public let status: String?
    public let due: String?
    public let links: [BrainLinkRef]?
    public let backlinks: [BrainLinkRef]?
}

public struct BrainProposal: Decodable, Identifiable, Equatable, Sendable {
    public let id: String
    public let kind: String
    public let path: String
    public let reason: String?
    public let grantName: String?
    public let status: String
}
