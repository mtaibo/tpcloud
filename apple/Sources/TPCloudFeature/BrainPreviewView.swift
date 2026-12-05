import SwiftUI
import TPCore
import TPUI

private enum BrainRoute: Hashable {
    case branch(String, String)
    case note(String)
    case tasks
    case requests
}

/// Mobile preview of TPCloud Brain: quick AI task capture, open tasks with 1-tap completion,
/// upcoming deadlines, project/subject overview, vault browser, full-text search, and native
/// Markdown note reader.
public struct BrainPreviewView: View {
    let client: BrainClient

    @Environment(\.openURL) private var openURL
    @State private var dashboard: BrainDashboard?
    @State private var isLoading = true
    @State private var loadError: String?

    @State private var captureText = ""
    @State private var isCapturing = false
    @State private var captureNotice: String?

    @State private var searchQuery = ""
    @State private var searchResults: [BrainSearchResult] = []
    @State private var isSearching = false

    private static let accent = Color.purple

    public init(client: BrainClient) {
        self.client = client
    }

    public var body: some View {
        List {
            if !searchQuery.trimmingCharacters(in: .whitespaces).isEmpty {
                searchResultsSection
            } else if isLoading && dashboard == nil {
                Section {
                    HStack {
                        Spacer()
                        ProgressView()
                            .padding(.vertical, 24)
                        Spacer()
                    }
                }
                .listRowBackground(Color.clear)
            } else if let loadError, dashboard == nil {
                Section {
                    ContentUnavailableView {
                        Label("Couldn't Load Brain", systemImage: "brain.head.profile")
                    } description: {
                        Text(loadError)
                    } actions: {
                        Button("Retry") { Task { await load() } }
                            .buttonStyle(.borderedProminent)
                    }
                }
                .listRowBackground(Color.clear)
            } else if let dashboard {
                quickCaptureSection
                statsSection(dashboard)
                if dashboard.status.pending > 0 {
                    pendingBannerSection(count: dashboard.status.pending)
                }
                if !dashboard.upcoming.isEmpty {
                    upcomingSection(dashboard.upcoming)
                }
                tasksSection(dashboard)
                if !dashboard.groups.isEmpty {
                    groupsSection(dashboard.groups)
                }
                exploreSection(dashboard)
                if !dashboard.recent.isEmpty {
                    recentSection(dashboard.recent)
                }
            }
        }
        .navigationTitle("Brain")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.large)
        #endif
        .searchable(text: $searchQuery, prompt: "Search notes…")
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button {
                    openURL(TPServer.current.brainURL)
                } label: {
                    Image(systemName: "safari")
                }
                .accessibilityLabel("Open Brain in Browser")
            }
        }
        .navigationDestination(for: BrainRoute.self) { route in
            switch route {
            case .branch(let path, let title):
                BrainBranchView(client: client, branch: path, title: title)
            case .note(let path):
                BrainNoteView(client: client, path: path)
            case .tasks:
                BrainTasksView(client: client) {
                    Task { await load() }
                }
            case .requests:
                BrainRequestsView(client: client) {
                    Task { await load() }
                }
            }
        }
        .refreshable { await load() }
        .task { await load() }
        .task(id: searchQuery) {
            let trimmed = searchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else {
                searchResults = []
                return
            }
            try? await Task.sleep(for: .milliseconds(220))
            guard !Task.isCancelled else { return }
            isSearching = true
            searchResults = (try? await client.search(query: trimmed)) ?? []
            isSearching = false
        }
        .tint(Self.accent)
    }

    // MARK: - Sections

    private var quickCaptureSection: some View {
        Section {
            HStack(spacing: 10) {
                TextField("Capture task or idea for AI…", text: $captureText, axis: .vertical)
                    .lineLimit(1...4)
                    .onSubmit { Task { await submitCapture() } }

                Button {
                    Task { await submitCapture() }
                } label: {
                    if isCapturing {
                        ProgressView()
                            .controlSize(.small)
                    } else {
                        Image(systemName: "arrow.up.circle.fill")
                            .font(.title2)
                            .foregroundStyle(captureText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? .gray : Self.accent)
                    }
                }
                .buttonStyle(.plain)
                .disabled(isCapturing || captureText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            .padding(.vertical, 2)

            if let captureNotice {
                Label(captureNotice, systemImage: "checkmark.circle.fill")
                    .font(.caption)
                    .foregroundStyle(.green)
            }
        } header: {
            Text("Quick Capture")
        } footer: {
            Text("Lands in tasks/inbox/ for your AIs to structure and link.")
        }
    }

    private func statsSection(_ d: BrainDashboard) -> some View {
        Section {
            HStack(spacing: 12) {
                statPill(value: "\(d.status.notes)", label: "Notes", symbol: "doc.text.fill", color: .purple)
                statPill(value: "\(d.tasksCounts.open)", label: "Tasks", symbol: "checklist", color: .indigo)
                statPill(value: "\(d.ais.count)", label: "AIs", symbol: "sparkles", color: .blue)
            }
            .listRowInsets(EdgeInsets(top: 6, leading: 0, bottom: 6, trailing: 0))
            .listRowBackground(Color.clear)
        }
    }

    private func statPill(value: String, label: String, symbol: String, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Image(systemName: symbol)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(color)
                Spacer()
            }
            Text(value)
                .font(.title2.weight(.bold).monospacedDigit())
            Text(label)
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.fill.tertiary, in: .rect(cornerRadius: 16))
    }

    private func pendingBannerSection(count: Int) -> some View {
        Section {
            NavigationLink(value: BrainRoute.requests) {
                HStack(spacing: 12) {
                    Image(systemName: "hand.raised.fill")
                        .foregroundStyle(.orange)
                        .font(.title3)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(count == 1 ? "1 pending AI request" : "\(count) pending AI requests")
                            .font(.subheadline.weight(.semibold))
                        Text("Tap to review and approve or reject")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    private func upcomingSection(_ items: [BrainUpcomingItem]) -> some View {
        Section("Upcoming") {
            ForEach(items.prefix(5)) { item in
                NavigationLink(value: BrainRoute.note(item.path)) {
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(item.title)
                                .font(.subheadline.weight(.medium))
                                .lineLimit(2)
                            if let summary = item.summary, !summary.isEmpty {
                                Text(summary)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                            }
                        }
                        Spacer(minLength: 8)
                        Text(item.due)
                            .font(.caption.weight(.semibold).monospacedDigit())
                            .foregroundStyle(.orange)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(.orange.opacity(0.14), in: .capsule)
                    }
                }
            }
        }
    }

    private func tasksSection(_ d: BrainDashboard) -> some View {
        Section {
            if d.tasks.isEmpty {
                Text("No open tasks.")
                    .foregroundStyle(.secondary)
                    .font(.subheadline)
            } else {
                ForEach(d.tasks.prefix(6)) { task in
                    BrainTaskRow(task: task) {
                        Task { await toggleTask(task) }
                    }
                }
            }

            NavigationLink(value: BrainRoute.tasks) {
                HStack {
                    Label("All Tasks & AI Inbox", systemImage: "checklist")
                    Spacer()
                    if d.tasksCounts.inbox > 0 {
                        Text("\(d.tasksCounts.inbox) inbox")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.purple)
                    }
                }
            }
        } header: {
            Text("Tasks")
        }
    }

    private func groupsSection(_ groups: [BrainGroupSummary]) -> some View {
        Section("Projects & University") {
            ForEach(groups.prefix(8)) { group in
                NavigationLink(value: BrainRoute.branch(group.path, group.title)) {
                    VStack(alignment: .leading, spacing: 3) {
                        HStack {
                            Image(systemName: group.kind == "udc" ? "graduationcap.fill" : "folder.fill")
                                .font(.footnote)
                                .foregroundStyle(group.kind == "udc" ? .blue : .purple)
                            Text(group.title)
                                .font(.subheadline.weight(.semibold))
                                .lineLimit(1)
                            Spacer()
                            Text("\(group.notes)")
                                .font(.caption.monospacedDigit())
                                .foregroundStyle(.secondary)
                        }
                        if let summary = group.summary, !summary.isEmpty {
                            Text(summary)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .lineLimit(2)
                        }
                    }
                    .padding(.vertical, 2)
                }
            }
        }
    }

    private func exploreSection(_ d: BrainDashboard) -> some View {
        Section("Vault") {
            NavigationLink(value: BrainRoute.branch("", "All Branches")) {
                Label("Browse All Branches", systemImage: "square.grid.2x2")
            }
            NavigationLink(value: BrainRoute.branch("me", "Me")) {
                Label("Me & Profile", systemImage: "person.fill")
            }
            NavigationLink(value: BrainRoute.branch("topics", "Topics")) {
                Label("Topics", systemImage: "lightbulb.fill")
            }
            NavigationLink(value: BrainRoute.branch("journal", "Journal")) {
                Label("Journal", systemImage: "book.closed.fill")
            }
            if d.inbox > 0 {
                NavigationLink(value: BrainRoute.branch("inbox", "Inbox")) {
                    LabeledContent {
                        Text("\(d.inbox)")
                    } label: {
                        Label("Inbox", systemImage: "tray.fill")
                    }
                }
            }
        }
    }

    private func recentSection(_ commits: [BrainCommit]) -> some View {
        Section("Recent Changes") {
            ForEach(commits.prefix(6)) { commit in
                VStack(alignment: .leading, spacing: 2) {
                    Text(commit.message)
                        .font(.subheadline)
                        .lineLimit(2)
                    HStack(spacing: 6) {
                        if let author = commit.author, !author.isEmpty {
                            Text(author)
                        }
                        if let time = commit.time {
                            Text("·")
                            Text(Date(timeIntervalSince1970: time).formatted(.relative(presentation: .named)))
                        }
                    }
                    .font(.caption)
                    .foregroundStyle(.secondary)
                }
                .padding(.vertical, 1)
            }
        }
    }

    @ViewBuilder
    private var searchResultsSection: some View {
        Section("Results") {
            if isSearching {
                ProgressView()
                    .frame(maxWidth: .infinity)
            } else if searchResults.isEmpty {
                Text("No notes matched “\(searchQuery)”.")
                    .foregroundStyle(.secondary)
            } else {
                ForEach(searchResults) { result in
                    NavigationLink(value: BrainRoute.note(result.path)) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(result.title)
                                .font(.subheadline.weight(.semibold))
                            Text(result.path)
                                .font(.caption2)
                                .foregroundStyle(.tertiary)
                            if let summary = result.summary, !summary.isEmpty {
                                Text(summary)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .lineLimit(2)
                            }
                        }
                        .padding(.vertical, 2)
                    }
                }
            }
        }
    }

    // MARK: - Actions

    private func load() async {
        isLoading = true
        loadError = nil
        do {
            dashboard = try await client.dashboard()
        } catch {
            loadError = apiErrorMessage(error)
        }
        isLoading = false
    }

    private func submitCapture() async {
        let trimmed = captureText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !isCapturing else { return }
        isCapturing = true
        defer { isCapturing = false }
        do {
            try await client.captureTask(text: trimmed)
            captureText = ""
            captureNotice = "Saved to AI task inbox."
            await load()
            try? await Task.sleep(for: .seconds(3))
            captureNotice = nil
        } catch {
            loadError = apiErrorMessage(error)
        }
    }

    private func toggleTask(_ task: BrainTaskItem) async {
        let next = (task.state == "done") ? "todo" : "done"
        try? await client.updateTaskState(path: task.path, state: next)
        await load()
    }
}

// MARK: - Task row

private struct BrainTaskRow: View {
    let task: BrainTaskItem
    let onToggle: () -> Void

    private var isDone: Bool { task.state == "done" || task.state == "cancelled" }

    private var priorityColor: Color {
        switch task.priority {
        case "urgent": .red
        case "high": .orange
        default: .secondary
        }
    }

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Button(action: onToggle) {
                Image(systemName: isDone ? "checkmark.circle.fill" : "circle")
                    .font(.title3)
                    .foregroundStyle(isDone ? .green : priorityColor)
            }
            .buttonStyle(.plain)
            .padding(.top, 1)

            NavigationLink(value: BrainRoute.note(task.path)) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(task.title)
                        .font(.subheadline.weight(.medium))
                        .strikethrough(isDone)
                        .foregroundStyle(isDone ? .secondary : .primary)
                        .lineLimit(2)

                    HStack(spacing: 6) {
                        if let project = task.projectTitle ?? task.project, !project.isEmpty {
                            Text(project)
                                .font(.caption2.weight(.semibold))
                                .foregroundStyle(.purple)
                        }
                        if task.priority == "urgent" || task.priority == "high" {
                            Text(task.priority.capitalized)
                                .font(.caption2.weight(.semibold))
                                .foregroundStyle(priorityColor)
                        }
                        if let due = task.due, !due.isEmpty {
                            Text(due)
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(.orange)
                        }
                    }
                }
            }
        }
        .padding(.vertical, 2)
    }
}

// MARK: - All Tasks & AI Inbox view

private struct BrainTasksView: View {
    let client: BrainClient
    let onChange: () -> Void

    enum Tab: String, CaseIterable {
        case open = "Open"
        case inbox = "AI Inbox"
        case done = "Done"
    }

    @State private var tab: Tab = .open
    @State private var response: BrainTasksResponse?
    @State private var isLoading = true

    var body: some View {
        List {
            Section {
                Picker("Filter", selection: $tab) {
                    ForEach(Tab.allCases, id: \.self) { t in
                        Text(t.rawValue).tag(t)
                    }
                }
                .pickerStyle(.segmented)
            }
            .listRowBackground(Color.clear)
            .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))

            if isLoading && response == nil {
                ProgressView().frame(maxWidth: .infinity)
            } else if let response {
                switch tab {
                case .open, .done:
                    if response.tasks.isEmpty {
                        Text(tab == .open ? "No open tasks." : "No completed tasks.")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(response.tasks) { task in
                            BrainTaskRow(task: task) {
                                Task {
                                    let next = (task.state == "done") ? "todo" : "done"
                                    try? await client.updateTaskState(path: task.path, state: next)
                                    await load()
                                    onChange()
                                }
                            }
                        }
                    }
                case .inbox:
                    if response.inbox.isEmpty {
                        Text("AI task inbox is empty.")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(response.inbox) { item in
                            NavigationLink(value: BrainRoute.note(item.path)) {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(item.title)
                                        .font(.subheadline.weight(.semibold))
                                    if let body = item.body, !body.isEmpty {
                                        Text(body)
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                            .lineLimit(3)
                                    }
                                }
                                .padding(.vertical, 2)
                            }
                        }
                    }
                }
            }
        }
        .navigationTitle("Tasks")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .task(id: tab) { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        isLoading = true
        let state = tab == .done ? "closed" : "open"
        response = try? await client.tasks(state: state, includeInbox: true)
        isLoading = false
    }
}

// MARK: - Branch browser

private struct BrainBranchView: View {
    let client: BrainClient
    let branch: String
    let title: String

    @State private var listing: BrainBranchListing?
    @State private var isLoading = true
    @State private var error: String?

    var body: some View {
        List {
            if isLoading && listing == nil {
                ProgressView().frame(maxWidth: .infinity)
            } else if let error {
                Text(error).foregroundStyle(.red)
            } else if let listing {
                if !listing.folders.isEmpty {
                    Section("Branches") {
                        ForEach(listing.folders) { folder in
                            NavigationLink(value: BrainRoute.branch(folder.path, folder.title)) {
                                VStack(alignment: .leading, spacing: 3) {
                                    HStack {
                                        Label(folder.title, systemImage: "folder.fill")
                                            .font(.subheadline.weight(.semibold))
                                        Spacer()
                                        Text("\(folder.notes)")
                                            .font(.caption.monospacedDigit())
                                            .foregroundStyle(.secondary)
                                    }
                                    if let summary = folder.summary, !summary.isEmpty {
                                        Text(summary)
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                            .lineLimit(2)
                                    }
                                }
                                .padding(.vertical, 2)
                            }
                        }
                    }
                }

                if !listing.notes.isEmpty {
                    Section("Notes") {
                        ForEach(listing.notes) { note in
                            NavigationLink(value: BrainRoute.note(note.path)) {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(note.title)
                                        .font(.subheadline.weight(.medium))
                                    if let summary = note.summary, !summary.isEmpty {
                                        Text(summary)
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                            .lineLimit(2)
                                    }
                                    if let updated = note.updated, !updated.isEmpty {
                                        Text(updated)
                                            .font(.caption2)
                                            .foregroundStyle(.tertiary)
                                    }
                                }
                                .padding(.vertical, 2)
                            }
                        }
                    }
                }
            }
        }
        .navigationTitle(title)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        isLoading = true
        error = nil
        do {
            listing = try await client.list(branch: branch)
        } catch {
            self.error = apiErrorMessage(error)
        }
        isLoading = false
    }
}

// MARK: - Note reader

private struct BrainNoteView: View {
    let client: BrainClient
    let path: String

    @State private var note: BrainNote?
    @State private var isLoading = true
    @State private var error: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if isLoading && note == nil {
                    ProgressView()
                        .frame(maxWidth: .infinity)
                        .padding(.top, 40)
                } else if let error {
                    Text(error).foregroundStyle(.red)
                } else if let note {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(note.title)
                            .font(.title2.weight(.bold))
                        HStack(spacing: 8) {
                            Text(note.path)
                                .font(.caption.monospaced())
                                .foregroundStyle(.secondary)
                            if let due = note.due, !due.isEmpty {
                                Text("Due \(due)")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(.orange)
                            }
                        }
                    }

                    Divider()

                    MarkdownBodyView(markdown: note.body)

                    if let links = note.links, !links.isEmpty {
                        linksBlock("Links", links: links)
                    }
                    if let backlinks = note.backlinks, !backlinks.isEmpty {
                        linksBlock("Linked From", links: backlinks)
                    }
                }
            }
            .padding(18)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .navigationTitle(note?.title ?? "")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .task { await load() }
    }

    private func linksBlock(_ heading: String, links: [BrainLinkRef]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Divider().padding(.top, 8)
            Text(heading)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(.secondary)
                .textCase(.uppercase)
            ForEach(links) { link in
                NavigationLink(value: BrainRoute.note(link.path)) {
                    HStack {
                        Image(systemName: "link")
                            .font(.caption)
                            .foregroundStyle(.purple)
                        Text(link.title)
                            .font(.subheadline)
                            .lineLimit(1)
                        Spacer()
                        Image(systemName: "chevron.right")
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                    }
                    .padding(.vertical, 6)
                    .padding(.horizontal, 12)
                    .background(.fill.tertiary, in: .rect(cornerRadius: 10))
                }
                .buttonStyle(.plain)
            }
        }
    }

    private func load() async {
        isLoading = true
        error = nil
        do {
            note = try await client.readNote(path: path)
        } catch {
            self.error = apiErrorMessage(error)
        }
        isLoading = false
    }
}

/// Clean native Markdown paragraph & heading renderer (no WebView overhead).
private struct MarkdownBodyView: View {
    let markdown: String

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                switch block {
                case .heading(let level, let text):
                    Text(inlineMarkdown(text))
                        .font(level == 1 ? .title3.weight(.bold) : level == 2 ? .headline : .subheadline.weight(.semibold))
                        .padding(.top, level <= 2 ? 6 : 2)
                case .bullet(let text):
                    HStack(alignment: .top, spacing: 8) {
                        Text("•")
                            .foregroundStyle(.purple)
                            .fontWeight(.bold)
                        Text(inlineMarkdown(text))
                            .font(.body)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                case .code(let code):
                    ScrollView(.horizontal, showsIndicators: false) {
                        Text(code)
                            .font(.caption.monospaced())
                            .padding(12)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(.fill.tertiary, in: .rect(cornerRadius: 10))
                case .paragraph(let text):
                    Text(inlineMarkdown(text))
                        .font(.body)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .textSelection(.enabled)
    }

    private enum Block {
        case heading(Int, String)
        case bullet(String)
        case code(String)
        case paragraph(String)
    }

    private var blocks: [Block] {
        var result: [Block] = []
        var inCode = false
        var codeLines: [String] = []
        var paraLines: [String] = []

        func flushPara() {
            if !paraLines.isEmpty {
                result.append(.paragraph(paraLines.joined(separator: " ")))
                paraLines.removeAll()
            }
        }

        for rawLine in markdown.components(separatedBy: .newlines) {
            let trimmed = rawLine.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("```") || trimmed.hasPrefix("~~~") {
                flushPara()
                if inCode {
                    result.append(.code(codeLines.joined(separator: "\n")))
                    codeLines.removeAll()
                    inCode = false
                } else {
                    inCode = true
                }
                continue
            }
            if inCode {
                codeLines.append(rawLine)
                continue
            }
            if trimmed.isEmpty {
                flushPara()
            } else if trimmed.hasPrefix("### ") {
                flushPara()
                result.append(.heading(3, String(trimmed.dropFirst(4))))
            } else if trimmed.hasPrefix("## ") {
                flushPara()
                result.append(.heading(2, String(trimmed.dropFirst(3))))
            } else if trimmed.hasPrefix("# ") {
                flushPara()
                result.append(.heading(1, String(trimmed.dropFirst(2))))
            } else if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") {
                flushPara()
                result.append(.bullet(String(trimmed.dropFirst(2))))
            } else {
                paraLines.append(trimmed)
            }
        }
        if inCode && !codeLines.isEmpty {
            result.append(.code(codeLines.joined(separator: "\n")))
        }
        flushPara()
        return result
    }

    private func inlineMarkdown(_ text: String) -> AttributedString {
        (try? AttributedString(markdown: text, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)))
            ?? AttributedString(text)
    }
}

// MARK: - Pending AI requests view

private struct BrainRequestsView: View {
    let client: BrainClient
    let onChange: () -> Void

    @State private var proposals: [BrainProposal] = []
    @State private var isLoading = true

    var body: some View {
        List {
            if isLoading && proposals.isEmpty {
                ProgressView().frame(maxWidth: .infinity)
            } else if proposals.isEmpty {
                ContentUnavailableView("No Pending Requests", systemImage: "checkmark.shield")
            } else {
                ForEach(proposals) { p in
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            Text(p.grantName ?? "AI")
                                .font(.headline)
                            Spacer()
                            Text(p.kind.capitalized)
                                .font(.caption.weight(.semibold))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 2)
                                .background(.orange.opacity(0.16), in: .capsule)
                                .foregroundStyle(.orange)
                        }
                        Text(p.path)
                            .font(.caption.monospaced())
                            .foregroundStyle(.secondary)
                        if let reason = p.reason, !reason.isEmpty {
                            Text(reason)
                                .font(.subheadline)
                        }
                        HStack(spacing: 10) {
                            Button("Allow 1h") {
                                Task { await approve(p.id, duration: "hour") }
                            }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.small)

                            Button("Forever") {
                                Task { await approve(p.id, duration: "forever") }
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.small)

                            Spacer()

                            Button("Reject", role: .destructive) {
                                Task { await reject(p.id) }
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                        }
                        .padding(.top, 2)
                    }
                    .padding(.vertical, 4)
                }
            }
        }
        .navigationTitle("AI Requests")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .task { await load() }
    }

    private func load() async {
        isLoading = true
        proposals = (try? await client.proposals()) ?? []
        isLoading = false
    }

    private func approve(_ id: String, duration: String) async {
        try? await client.approveRequest(id: id, duration: duration)
        await load()
        onChange()
    }

    private func reject(_ id: String) async {
        try? await client.rejectProposal(id: id)
        await load()
        onChange()
    }
}
