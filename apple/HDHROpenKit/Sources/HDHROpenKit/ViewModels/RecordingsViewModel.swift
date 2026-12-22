import Foundation

public enum RecordingCategoryFilter: String, CaseIterable, Identifiable, Sendable {
    case all = "All"
    case shows = "Shows"
    case movies = "Movies"
    case sports = "Sports"
    case inProgress = "In Progress"

    public var id: String {
        rawValue
    }
}

@MainActor
public final class RecordingsViewModel: ObservableObject {
    @Published public private(set) var recordings: [HDHomeRunRecording] = []
    @Published public private(set) var recordingRules: [HDHomeRunRecordingRule] = []
    @Published public private(set) var scheduledAirings: [ScheduledAiring] = []
    @Published public private(set) var dvrInfo: HDHomeRunDvrInfo?
    /// The household's default padding for new rules; nil until loaded or if it can't be read.
    @Published public private(set) var paddingDefaults: RecordingRuleDefaults?
    @Published public var selectedFilter: RecordingCategoryFilter = .all
    @Published public private(set) var isLoading = false
    @Published public private(set) var error: String?

    /// Debounced server-backed search term - mirrors the web/Android clients'
    /// 300ms debounce. Setting it (e.g. from `.searchable(text:)`) cancels any
    /// pending reload and schedules a new one, so only the last-settled value
    /// in a burst of keystrokes actually reaches the server.
    @Published public var searchQuery = "" {
        didSet {
            guard searchQuery != oldValue else { return }
            searchDebounceTask?.cancel()
            searchDebounceTask = Task { [weak self] in
                try? await Task.sleep(nanoseconds: 300_000_000)
                guard !Task.isCancelled else { return }
                await self?.loadRecordings()
            }
        }
    }

    private var searchDebounceTask: Task<Void, Never>?

    private let apiClient: APIClient

    public init(apiClient: APIClient) {
        self.apiClient = apiClient
    }

    public var filteredRecordings: [HDHomeRunRecording] {
        switch selectedFilter {
        case .all:
            recordings
        case .shows:
            recordings.filter { $0.categoryType == "shows" || ($0.categoryType == nil && $0.seasonNumber != nil) }
        case .movies:
            recordings.filter { $0.categoryType == "movies" || $0.category?.lowercased().contains("movie") == true }
        case .sports:
            recordings.filter { $0.categoryType == "sports" || $0.category?.lowercased().contains("sport") == true }
        case .inProgress:
            recordings.filter(\.isInProgress)
        }
    }

    public var inProgressRecordings: [HDHomeRunRecording] {
        recordings.filter(\.isInProgress)
    }

    public var completedRecordings: [HDHomeRunRecording] {
        recordings.filter { !$0.isInProgress }
    }

    public func loadData() async {
        isLoading = true
        error = nil
        defer { isLoading = false }

        async let recsTask = loadRecordings()
        async let rulesTask = loadRules()
        async let infoTask = loadDvrInfo()

        _ = await (recsTask, rulesTask, infoTask)
    }

    public func loadRecordings() async {
        do {
            recordings = try await apiClient.listRecordings(search: searchQuery.isEmpty ? nil : searchQuery)
        } catch {
            self.error = error.localizedDescription
            Log.dvr.error("Failed to load recordings: \(error.localizedDescription)")
        }
    }

    public func loadRules() async {
        do {
            recordingRules = try await apiClient.listRecordingRules()
        } catch {
            Log.dvr.warning("Failed to load rules: \(error.localizedDescription)")
        }
    }

    /// Loads the default padding once; a failure only loses the hint, since
    /// the server applies the default to a rule that leaves padding unset.
    public func loadPaddingDefaults() async {
        guard paddingDefaults == nil else { return }
        do {
            paddingDefaults = try await apiClient.recordingRuleDefaults()
        } catch {
            Log.dvr.warning("Failed to load padding defaults: \(error.localizedDescription)")
        }
    }

    public func loadScheduledAirings() async {
        do {
            scheduledAirings = try await apiClient.listScheduledAirings()
        } catch {
            Log.dvr.warning("Failed to load upcoming airings: \(error.localizedDescription)")
        }
    }

    /// Loads now, and once more because the server works out a changed
    /// rule's airings just after it answers.
    public func refreshScheduledAirings(settleNanoseconds: UInt64 = 2_000_000_000) async {
        await loadScheduledAirings()
        try? await Task.sleep(nanoseconds: settleNanoseconds)
        guard !Task.isCancelled else { return }
        await loadScheduledAirings()
    }

    public func loadDvrInfo() async {
        do {
            dvrInfo = try await apiClient.getDvrInfo()
        } catch {
            Log.dvr.debug("Failed to load DVR info: \(error.localizedDescription)")
        }
    }

    public func deleteRecording(_ recording: HDHomeRunRecording) async throws {
        guard let id = recording.recordingId else { return }
        try await apiClient.deleteRecording(id: id)
        recordings.removeAll { $0.recordingId == id }
    }

    public func setRecordingProtected(_ recording: HDHomeRunRecording, isProtected: Bool) async throws {
        guard let id = recording.recordingId else { return }
        let result = try await apiClient.setRecordingProtected(id: id, isProtected: isProtected)
        // The parts of an interrupted recording are protected together.
        recordings = recordings.map { recording in
            guard let id = recording.recordingId, result.recordingIds.contains(id) else { return recording }
            var updated = recording
            updated.isProtected = result.isProtected
            return updated
        }
    }

    public func setAiringCancelled(id: String, cancelled: Bool) async throws {
        scheduledAirings = try await apiClient.setAiringCancelled(id: id, cancelled: cancelled)
        // Skipping the only airing of a single-episode rule removes the rule.
        if !scheduledAirings.contains(where: { $0.id == id }) {
            await loadRules()
        }
    }

    public func deleteRule(ruleId: String) async throws {
        recordingRules = try await apiClient.deleteRecordingRule(id: ruleId)
    }

    public func addRecordingRule(payload: AddRecordingRulePayload) async throws {
        recordingRules = try await apiClient.addRecordingRule(payload: payload)
    }

    public func updateRecordingRule(ruleId: String, payload: AddRecordingRulePayload) async throws {
        recordingRules = try await apiClient.updateRecordingRule(id: ruleId, payload: payload)
    }

    /// Creates a standalone standing rule from scratch (no backing airing) —
    /// used by rules-management screens' "Add Keyword Rule" flow. Mirrors
    /// the web client's `HDHomeRunKeywordRuleDialog`: keyword/contains rules
    /// are builtin-DVR-only, enforced server-side regardless of `server`.
    public func createKeywordRule(title: String, options: RecordingRuleOptions) async throws {
        let payload = AddRecordingRulePayload(
            seriesId: "auto",
            channel: options.channel,
            title: title,
            titleMatchMode: options.titleMatchMode,
            keywordQuery: options.keywordQuery,
            recentOnly: options.recentOnly,
            startPadding: options.startPadding,
            endPadding: options.endPadding,
            maxEpisodesToKeep: options.maxEpisodesToKeep,
            server: options.server
        )
        try await addRecordingRule(payload: payload)
    }
}
