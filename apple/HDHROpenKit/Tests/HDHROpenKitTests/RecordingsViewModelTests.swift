import XCTest
@testable import HDHROpenKit

@MainActor
final class RecordingsViewModelTests: XCTestCase {
    private func makeMockedAPIClient() -> APIClient {
        APIClient(baseURL: URL(string: "http://localhost:8000")!, session: MockURLProtocol.makeSession())
    }

    override func tearDown() {
        MockURLProtocol.handlers = [:]
        super.tearDown()
    }

    /// Populates `vm.recordings` via the real load path (recordings is a
    /// private(set) property, so tests go through the mocked API rather than
    /// poking internal state directly).
    private func loadRecordings(_ vm: RecordingsViewModel, json: String) async {
        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data(json.utf8), 200)
        await vm.loadRecordings()
    }

    // MARK: - Padding defaults

    func testLoadPaddingDefaultsDecodesServerValues() async {
        MockURLProtocol.handlers["/api/dvr/recording-rules/defaults"] = (
            Data(#"{"start_padding_seconds": 30, "end_padding_seconds": 120}"#.utf8), 200
        )
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())

        await vm.loadPaddingDefaults()

        XCTAssertEqual(vm.paddingDefaults, RecordingRuleDefaults(startPaddingSeconds: 30, endPaddingSeconds: 120))
        XCTAssertEqual(vm.paddingDefaults?.newRuleHint, "Left at 0, the server default applies: 30s early, 2 min late.")
    }

    func testLoadPaddingDefaultsFailureLeavesNil() async {
        MockURLProtocol.handlers["/api/dvr/recording-rules/defaults"] = (Data("{}".utf8), 500)
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())

        await vm.loadPaddingDefaults()

        XCTAssertNil(vm.paddingDefaults)
    }

    func testFormatPaddingSeconds() {
        XCTAssertEqual(RecordingRuleDefaults.format(seconds: 0), "0s")
        XCTAssertEqual(RecordingRuleDefaults.format(seconds: 45), "45s")
        XCTAssertEqual(RecordingRuleDefaults.format(seconds: 120), "2 min")
        XCTAssertEqual(RecordingRuleDefaults.format(seconds: 90), "1 min 30s")
    }

    // MARK: - Filter branches

    func testFilteredRecordingsAllReturnsEverything() async {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await loadRecordings(vm, json: """
        [{"recording_id": "1", "title": "A"}, {"recording_id": "2", "title": "B", "category_type": "movies"}]
        """)
        vm.selectedFilter = .all
        XCTAssertEqual(vm.filteredRecordings.count, 2)
    }

    func testFilteredRecordingsShowsByCategoryType() async {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await loadRecordings(vm, json: """
        [
            {"recording_id": "1", "title": "A", "category_type": "shows"},
            {"recording_id": "2", "title": "B", "season_number": 3},
            {"recording_id": "3", "title": "C", "category_type": "movies"}
        ]
        """)
        vm.selectedFilter = .shows
        XCTAssertEqual(Set(vm.filteredRecordings.map(\.recordingId)), ["1", "2"])
    }

    func testFilteredRecordingsMoviesByTypeOrCategoryText() async {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await loadRecordings(vm, json: """
        [
            {"recording_id": "1", "title": "A", "category_type": "movies"},
            {"recording_id": "2", "title": "B", "category": "Action Movie"},
            {"recording_id": "3", "title": "C", "category_type": "shows"}
        ]
        """)
        vm.selectedFilter = .movies
        XCTAssertEqual(Set(vm.filteredRecordings.map(\.recordingId)), ["1", "2"])
    }

    func testFilteredRecordingsSportsByTypeOrCategoryText() async {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await loadRecordings(vm, json: """
        [
            {"recording_id": "1", "title": "A", "category_type": "sports"},
            {"recording_id": "2", "title": "B", "category": "Live Sporting Event"},
            {"recording_id": "3", "title": "C", "category_type": "shows"}
        ]
        """)
        vm.selectedFilter = .sports
        XCTAssertEqual(Set(vm.filteredRecordings.map(\.recordingId)), ["1", "2"])
    }

    func testFilteredRecordingsInProgress() async {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        let future = Date().timeIntervalSince1970 + 3600
        let past = Date().timeIntervalSince1970 - 3600
        await loadRecordings(vm, json: """
        [{"recording_id": "1", "title": "A", "record_end": \(future)}, {"recording_id": "2", "title": "B", "record_end": \(past)}]
        """)
        vm.selectedFilter = .inProgress
        XCTAssertEqual(vm.filteredRecordings.map(\.recordingId), ["1"])
    }

    func testInProgressAndCompletedRecordings() async {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        let future = Date().timeIntervalSince1970 + 3600
        let past = Date().timeIntervalSince1970 - 3600
        await loadRecordings(vm, json: """
        [{"recording_id": "1", "title": "A", "record_end": \(future)}, {"recording_id": "2", "title": "B", "record_end": \(past)}]
        """)
        XCTAssertEqual(vm.inProgressRecordings.map(\.recordingId), ["1"])
        XCTAssertEqual(vm.completedRecordings.map(\.recordingId), ["2"])
    }

    // MARK: - Loading states

    func testLoadDataPopulatesRecordingsRulesAndDvrInfo() async {
        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data("""
        [{"recording_id": "rec1", "title": "Show 1"}]
        """.utf8), 200)
        MockURLProtocol.handlers["/api/dvr/recording-rules"] = (Data("""
        [{"RecordingRuleID": "rule1", "SeriesID": "series1", "Title": "Rule Show"}]
        """.utf8), 200)
        MockURLProtocol.handlers["/api/dvr/info"] = (Data("""
        {"friendly_name": "HDHomeRun DVR", "is_builtin": true}
        """.utf8), 200)

        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await vm.loadData()

        XCTAssertFalse(vm.isLoading)
        XCTAssertEqual(vm.recordings.count, 1)
        XCTAssertEqual(vm.recordingRules.count, 1)
        XCTAssertNotNil(vm.dvrInfo)
        XCTAssertNil(vm.error)
    }

    func testLoadRecordingsFailureSetsError() async {
        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data("{\"detail\":\"boom\"}".utf8), 500)

        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await vm.loadRecordings()

        XCTAssertNotNil(vm.error)
        XCTAssertTrue(vm.recordings.isEmpty)
    }

    func testLoadRulesFailureIsSilent() async {
        MockURLProtocol.handlers["/api/dvr/recording-rules"] = (Data("{\"detail\":\"boom\"}".utf8), 500)

        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await vm.loadRules()

        XCTAssertTrue(vm.recordingRules.isEmpty)
        XCTAssertNil(vm.error)
    }

    func testLoadDvrInfoFailureIsSilent() async {
        MockURLProtocol.handlers["/api/dvr/info"] = (Data("{\"detail\":\"boom\"}".utf8), 500)

        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await vm.loadDvrInfo()

        XCTAssertNil(vm.dvrInfo)
        XCTAssertNil(vm.error)
    }

    // MARK: - Recording rule CRUD

    func testDeleteRecordingRemovesFromList() async throws {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await loadRecordings(vm, json: """
        [{"recording_id": "rec1", "title": "A"}, {"recording_id": "rec2", "title": "B"}]
        """)
        MockURLProtocol.handlers["/api/dvr/recordings/rec1"] = (Data("{}".utf8), 200)

        try await vm.deleteRecording(XCTUnwrap(vm.recordings.first { $0.recordingId == "rec1" }))

        XCTAssertEqual(vm.recordings.map(\.recordingId), ["rec2"])
    }

    func testDeleteRecordingWithNilIdIsNoOp() async throws {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await loadRecordings(vm, json: """
        [{"recording_id": "rec1", "title": "A"}]
        """)
        let recordingWithoutId = HDHomeRunRecording(title: "No ID")

        try await vm.deleteRecording(recordingWithoutId)

        XCTAssertEqual(vm.recordings.map(\.recordingId), ["rec1"])
    }

    func testDeleteRuleUpdatesRecordingRules() async throws {
        MockURLProtocol.handlers["/api/dvr/recording-rules/rule1"] = (Data("""
        [{"RecordingRuleID": "rule2", "SeriesID": "series2", "Title": "Remaining Rule"}]
        """.utf8), 200)

        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        try await vm.deleteRule(ruleId: "rule1")

        XCTAssertEqual(vm.recordingRules.map(\.recordingRuleId), ["rule2"])
    }

    func testAddRecordingRuleUpdatesRecordingRules() async throws {
        MockURLProtocol.handlers["/api/dvr/recording-rules"] = (Data("""
        [{"RecordingRuleID": "rule1", "SeriesID": "series1", "Title": "New Rule"}]
        """.utf8), 200)

        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        let payload = AddRecordingRulePayload(seriesId: "series1", title: "New Rule")
        try await vm.addRecordingRule(payload: payload)

        XCTAssertEqual(vm.recordingRules.map(\.recordingRuleId), ["rule1"])
    }

    func testUpdateRecordingRuleUpdatesRecordingRules() async throws {
        MockURLProtocol.handlers["/api/dvr/recording-rules/rule1"] = (Data("""
        [{"RecordingRuleID": "rule1", "SeriesID": "series1", "Title": "Updated Rule"}]
        """.utf8), 200)

        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        let payload = AddRecordingRulePayload(seriesId: "series1", title: "Updated Rule")
        try await vm.updateRecordingRule(ruleId: "rule1", payload: payload)

        XCTAssertEqual(vm.recordingRules.first?.title, "Updated Rule")
    }

    func testCreateKeywordRuleAddsRule() async throws {
        MockURLProtocol.handlers["/api/dvr/recording-rules"] = (Data("""
        [{"RecordingRuleID": "kw1", "SeriesID": "auto", "Title": "Breaking News", "KeywordQuery": "breaking"}]
        """.utf8), 200)

        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        var options = RecordingRuleOptions()
        options.keywordQuery = "breaking"
        options.titleMatchMode = "contains"
        try await vm.createKeywordRule(title: "Breaking News", options: options)

        XCTAssertEqual(vm.recordingRules.first?.keywordQuery, "breaking")
    }

    // MARK: - Debounced search

    /// Well inside the 300ms production debounce window (real `Task.sleep`,
    /// no virtual clock exists for this ViewModel).
    private static let belowDebounceWindowNanos: UInt64 = 100_000_000

    /// Polls rather than sleeping a fixed time past the debounce window: how
    /// long the reload takes after that depends on how busy the machine is.
    private func waitForRecordings(_ vm: RecordingsViewModel, _ ids: Set<String?>) async throws {
        let deadline = Date().addingTimeInterval(10)
        while Set(vm.recordings.map(\.recordingId)) != ids, Date() < deadline {
            try await Task.sleep(nanoseconds: 10_000_000)
        }
    }

    func testSettingSearchQueryDoesNotReloadBeforeDebounceWindowElapses() async throws {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await loadRecordings(vm, json: """
        [{"recording_id": "1", "title": "Unfiltered"}]
        """)
        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data("""
        [{"recording_id": "2", "title": "Matched"}]
        """.utf8), 200)

        vm.searchQuery = "match"
        try await Task.sleep(nanoseconds: Self.belowDebounceWindowNanos)

        XCTAssertEqual(vm.recordings.map(\.recordingId), ["1"], "reload must not fire before the debounce window elapses")
    }

    func testSettingSearchQueryReloadsAfterDebounceWindowElapses() async throws {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await loadRecordings(vm, json: """
        [{"recording_id": "1", "title": "Unfiltered"}]
        """)
        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data("""
        [{"recording_id": "2", "title": "Matched"}]
        """.utf8), 200)

        vm.searchQuery = "match"
        try await waitForRecordings(vm, ["2"])

        XCTAssertEqual(vm.recordings.map(\.recordingId), ["2"])
    }

    func testRapidlyChangingSearchQueryOnlyReloadsForTheLastSettledValue() async throws {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data("""
        [{"recording_id": "stale", "title": "Should not win"}]
        """.utf8), 200)

        vm.searchQuery = "m"
        try await Task.sleep(nanoseconds: Self.belowDebounceWindowNanos)
        vm.searchQuery = "ma"
        try await Task.sleep(nanoseconds: Self.belowDebounceWindowNanos)

        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data("""
        [{"recording_id": "final", "title": "The settled query"}]
        """.utf8), 200)
        vm.searchQuery = "match"

        try await waitForRecordings(vm, ["final"])

        XCTAssertEqual(vm.recordings.map(\.recordingId), ["final"], "only the last-settled query should have reached the server")
    }

    func testClearingSearchQueryReloadsWithoutSearchParam() async throws {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data("""
        [{"recording_id": "matched", "title": "Matched"}]
        """.utf8), 200)
        vm.searchQuery = "match"
        try await waitForRecordings(vm, ["matched"])
        XCTAssertEqual(vm.recordings.map(\.recordingId), ["matched"])

        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data("""
        [{"recording_id": "1", "title": "Everything"}, {"recording_id": "2", "title": "Again"}]
        """.utf8), 200)
        vm.searchQuery = ""

        try await waitForRecordings(vm, ["1", "2"])

        XCTAssertEqual(Set(vm.recordings.map(\.recordingId)), ["1", "2"])
    }

    func testManualReloadCarriesTheActiveSearchTerm() async throws {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data("""
        [{"recording_id": "matched", "title": "Matched"}]
        """.utf8), 200)
        vm.searchQuery = "match"
        try await waitForRecordings(vm, ["matched"])
        XCTAssertEqual(vm.recordings.map(\.recordingId), ["matched"])

        // A manual refresh (e.g. the toolbar's refresh button, which calls
        // loadData() -> loadRecordings() with no explicit search argument)
        // must still re-issue the currently active search term.
        MockURLProtocol.handlers["/api/dvr/recordings"] = (Data("""
        [{"recording_id": "still-matched", "title": "Matched Show"}]
        """.utf8), 200)
        await vm.loadRecordings()

        XCTAssertEqual(vm.recordings.map(\.recordingId), ["still-matched"])
    }

    func testAddRecordingRuleFailurePropagatesAndLeavesRulesUnchanged() async {
        MockURLProtocol.handlers["/api/dvr/recording-rules"] = (Data("{\"detail\":\"nope\"}".utf8), 500)

        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        let payload = AddRecordingRulePayload(seriesId: "series1", title: "New Rule")

        do {
            try await vm.addRecordingRule(payload: payload)
            XCTFail("expected error to be thrown")
        } catch {
            XCTAssertTrue(vm.recordingRules.isEmpty)
        }
    }

    // MARK: - Protecting recordings

    func testProtectingARecordingUpdatesEveryPart() async throws {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await loadRecordings(vm, json: """
        [
            {"recording_id": "1", "title": "A", "provider": "builtin"},
            {"recording_id": "2", "title": "A", "provider": "builtin"},
            {"recording_id": "3", "title": "B", "provider": "builtin", "protected": false}
        ]
        """)
        MockURLProtocol.handlers["/api/dvr/recordings/1"] = (Data(#"{"recording_ids": ["1", "2"], "protected": true}"#.utf8), 200)

        try await vm.setRecordingProtected(vm.recordings[0], isProtected: true)

        XCTAssertEqual(vm.recordings.map { $0.isProtected == true }, [true, true, false])
    }

    func testOnlyBuiltinRecordingsCanBeProtected() {
        XCTAssertTrue(HDHomeRunRecording(recordingId: "1", title: "A", provider: "builtin").canProtect)
        XCTAssertFalse(HDHomeRunRecording(recordingId: "1", title: "A", provider: "hdhomerun").canProtect)
        XCTAssertFalse(HDHomeRunRecording(title: "A", provider: "builtin").canProtect)
    }

    func testFailedProtectLeavesTheRecordingAlone() async {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        await loadRecordings(vm, json: #"[{"recording_id": "1", "title": "A", "provider": "builtin"}]"#)

        do {
            try await vm.setRecordingProtected(vm.recordings[0], isProtected: true)
            XCTFail("Expected the 404 to be thrown")
        } catch {
            XCTAssertNil(vm.recordings[0].isProtected)
        }
    }

    // MARK: - Upcoming airings

    private func airingJSON(status: String) -> Data {
        Data("""
        [{"id": "sched_r1_7.1_100", "rule_id": "r1", "title": "Show", "episode_title": "Owls", "season_number": 2,
          "episode_number": 4, "channel_number": "7.1", "start": 100, "record_start": 90, "record_end": 200,
          "status": "\(status)"}]
        """.utf8)
    }

    func testSkippingAnAiringKeepsItListedAsSkipped() async throws {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        MockURLProtocol.handlers["/api/dvr/scheduled"] = (airingJSON(status: "scheduled"), 200)
        await vm.loadScheduledAirings()
        XCTAssertEqual(vm.scheduledAirings.first?.isSkipped, false)
        XCTAssertEqual(vm.scheduledAirings.first?.episodeDescription, "S2:E4 • Owls")
        MockURLProtocol.handlers["/api/dvr/scheduled/sched_r1_7.1_100"] = (airingJSON(status: "cancelled"), 200)

        try await vm.setAiringCancelled(id: "sched_r1_7.1_100", cancelled: true)

        XCTAssertEqual(vm.scheduledAirings.map(\.isSkipped), [true])
    }

    func testSkippingTheOnlyAiringOfARuleReloadsTheRules() async throws {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        MockURLProtocol.handlers["/api/dvr/recording-rules"] = (Data("[]".utf8), 200)
        MockURLProtocol.handlers["/api/dvr/scheduled/sched_r1_7.1_100"] = (Data("[]".utf8), 200)
        MockURLProtocol.resetLog()

        try await vm.setAiringCancelled(id: "sched_r1_7.1_100", cancelled: true)

        XCTAssertEqual(MockURLProtocol.requestLog, ["/api/dvr/scheduled/sched_r1_7.1_100", "/api/dvr/recording-rules"])
    }

    func testRefreshLoadsAgainAndAFailureKeepsTheList() async {
        let vm = RecordingsViewModel(apiClient: makeMockedAPIClient())
        MockURLProtocol.enqueueResponse(airingJSON(status: "in_progress"), status: 200, for: "/api/dvr/scheduled")

        await vm.refreshScheduledAirings(settleNanoseconds: 1)

        XCTAssertEqual(vm.scheduledAirings.map(\.isInProgress), [true])
        XCTAssertNil(vm.error)
    }

    func testScheduledAiringIdIsEncodedInThePath() {
        XCTAssertEqual(APIEndpoints.scheduledAiring("sched/ 1"), "/api/dvr/scheduled/sched%2F%201")
    }

    func testEpisodeDescriptionWithoutSeasonOrTitle() {
        XCTAssertEqual(
            ScheduledAiring(id: "a", title: "A", episodeNumber: 4, channelNumber: "7.1", start: 1, status: "scheduled").episodeDescription,
            "Ep 4"
        )
        XCTAssertNil(ScheduledAiring(id: "a", title: "A", channelNumber: "7.1", start: 1, status: "scheduled").episodeDescription)
    }
}
