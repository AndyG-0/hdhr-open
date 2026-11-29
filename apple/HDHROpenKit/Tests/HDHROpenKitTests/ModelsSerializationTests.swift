import XCTest
@testable import HDHROpenKit

final class ModelsSerializationTests: XCTestCase {
    func testDecodeChannel() throws {
        let json = try XCTUnwrap("""
        {
            "channel_number": "5.1",
            "name": "KING-DT",
            "is_hd": true,
            "is_drm": false,
            "stream_url": "http://192.168.1.50:5004/auto/v5.1",
            "playback_url": "/api/streaming/stream/5.1",
            "now": {
                "title": "Evening News",
                "start": 1700000000,
                "end": 1700003600
            },
            "next": null
        }
        """.data(using: .utf8))

        let channel = try JSONDecoder().decode(HDHomeRunChannel.self, from: json)
        XCTAssertEqual(channel.channelNumber, "5.1")
        XCTAssertEqual(channel.name, "KING-DT")
        XCTAssertTrue(channel.isHD)
        XCTAssertEqual(channel.now?.title, "Evening News")
    }

    func testDecodeGuideEntry() throws {
        let json = try XCTUnwrap("""
        {
            "series_id": "SH123",
            "title": "Cosmos: A Spacetime Odyssey",
            "episode_title": "Standing Up in the Milky Way",
            "season_number": 1,
            "episode_number": "1",
            "synopsis": "A journey across time and space.",
            "start": 1700000000,
            "end": 1700003600,
            "original_airdate": "2023-11-14",
            "image_url": "http://example.com/poster.jpg",
            "channel_number": "4.1",
            "category": "Documentary, Science",
            "is_new": true,
            "has_cc": true,
            "audio": "stereo"
        }
        """.data(using: .utf8))

        let entry = try JSONDecoder().decode(HDHomeRunGuideEntry.self, from: json)
        XCTAssertEqual(entry.title, "Cosmos: A Spacetime Odyssey")
        XCTAssertEqual(entry.episodeTitle, "Standing Up in the Milky Way")
        XCTAssertEqual(entry.seasonNumber, 1)
        XCTAssertEqual(entry.formattedEpisodeDesignation, "S1E1")
        XCTAssertEqual(entry.category, "Documentary, Science")
        XCTAssertEqual(entry.isNew, true)
        XCTAssertEqual(entry.hasCC, true)
        XCTAssertEqual(entry.formattedAudio, "STEREO")
    }

    func testDecodeRecording() throws {
        let json = try XCTUnwrap("""
        {
            "recording_id": "rec_999",
            "title": "Cosmos: A Spacetime Odyssey",
            "episode_title": "Standing Up in the Milky Way",
            "season_number": 1,
            "episode_number": "1",
            "start": 1700000000,
            "record_end": 1700003600,
            "play_url": "/api/dvr/rec_999.mpg",
            "duration_seconds": 3600.0,
            "file_size_bytes": 4500000000
        }
        """.data(using: .utf8))

        let rec = try JSONDecoder().decode(HDHomeRunRecording.self, from: json)
        XCTAssertEqual(rec.recordingId, "rec_999")
        XCTAssertEqual(rec.title, "Cosmos: A Spacetime Odyssey")
        XCTAssertEqual(rec.episodeDesignation, "S1:E1")
        XCTAssertEqual(rec.formattedDuration, "1h 0m")
        XCTAssertTrue(rec.formattedFileSize.contains("GB"))
        XCTAssertFalse(rec.isHDHomeRunNative)
    }

    func testDecodeHDHomeRunNativeRecording() throws {
        let json = try XCTUnwrap("""
        {
            "recording_id": "EP012345670001",
            "title": "Local News",
            "episode_title": null,
            "channel_number": "4.1",
            "channel_name": "NBC",
            "start": 1700000000,
            "record_end": 1700001800,
            "play_url": "http://192.168.1.50:50000/recorded/12345678",
            "duration_seconds": 1800.0,
            "provider": "hdhomerun",
            "is_dvr_file": true
        }
        """.data(using: .utf8))

        let rec = try JSONDecoder().decode(HDHomeRunRecording.self, from: json)
        XCTAssertEqual(rec.recordingId, "EP012345670001")
        XCTAssertEqual(rec.title, "Local News")
        XCTAssertEqual(rec.playUrl, "http://192.168.1.50:50000/recorded/12345678")
        XCTAssertTrue(rec.isHDHomeRunNative)
        XCTAssertEqual(rec.formattedDuration, "30m")
    }

    func testDecodeRecordingRuleWithKeywords() throws {
        let json = try XCTUnwrap("""
        {
            "RecordingRuleID": "rule_kw_123",
            "SeriesID": "auto",
            "Title": "College Football",
            "ChannelOnly": "5.1",
            "RecentOnly": 0,
            "StartPadding": 60,
            "EndPadding": 120,
            "MaxEpisodesToKeep": 5,
            "TitleMatchMode": "contains",
            "KeywordQuery": "Ohio State, Michigan",
            "Provider": "builtin"
        }
        """.data(using: .utf8))

        let rule = try JSONDecoder().decode(HDHomeRunRecordingRule.self, from: json)
        XCTAssertEqual(rule.recordingRuleId, "rule_kw_123")
        XCTAssertEqual(rule.seriesId, "auto")
        XCTAssertEqual(rule.title, "College Football")
        XCTAssertEqual(rule.titleMatchMode, "contains")
        XCTAssertEqual(rule.keywordQuery, "Ohio State, Michigan")
        XCTAssertEqual(rule.maxEpisodesToKeep, 5)
        XCTAssertEqual(rule.provider, "builtin")
    }

    func testDecodeRecordingDetailWithCommercialSegments() throws {
        let json = try XCTUnwrap("""
        {
            "is_in_progress": false,
            "duration_seconds": 1800.0,
            "video": null,
            "audio": [],
            "has_captions": false,
            "transcode": { "transcoding": false, "hardware": false },
            "commercial_segments": [
                { "start_seconds": 120.0, "end_seconds": 180.0 },
                { "start_seconds": 900.0, "end_seconds": 960.0 }
            ]
        }
        """.data(using: .utf8))

        let detail = try JSONDecoder().decode(HDHomeRunRecordingDetail.self, from: json)
        XCTAssertEqual(detail.commercialSegments.count, 2)
        XCTAssertEqual(detail.commercialSegments[0].startSeconds, 120.0)
        XCTAssertEqual(detail.commercialSegments[0].endSeconds, 180.0)
        XCTAssertEqual(detail.commercialSegments[1].startSeconds, 900.0)
    }

    func testDecodeRecordingDetailWithoutCommercialSegmentsDefaultsToEmpty() throws {
        let json = try XCTUnwrap("""
        {
            "is_in_progress": true,
            "duration_seconds": null,
            "video": null,
            "audio": [],
            "has_captions": false,
            "transcode": { "transcoding": false, "hardware": false }
        }
        """.data(using: .utf8))

        let detail = try JSONDecoder().decode(HDHomeRunRecordingDetail.self, from: json)
        XCTAssertTrue(detail.commercialSegments.isEmpty)
    }

    func testEncodeAddRecordingRulePayloadExactTitle() throws {
        let payload = AddRecordingRulePayload(
            seriesId: "auto",
            title: "Evening News",
            titleMatchMode: "exact"
        )
        let json = try encodeToDictionary(payload)
        XCTAssertEqual(json["title"] as? String, "Evening News")
        XCTAssertEqual(json["title_match_mode"] as? String, "exact")
    }

    func testEncodeAddRecordingRulePayloadContainsTitle() throws {
        let payload = AddRecordingRulePayload(
            seriesId: "auto",
            title: "Football",
            titleMatchMode: "contains"
        )
        let json = try encodeToDictionary(payload)
        XCTAssertEqual(json["title_match_mode"] as? String, "contains")
    }

    func testEncodeAddRecordingRulePayloadKeywordQuery() throws {
        let payload = AddRecordingRulePayload(
            seriesId: "auto",
            keywordQuery: "Ohio State, Michigan",
            server: "builtin"
        )
        let json = try encodeToDictionary(payload)
        XCTAssertEqual(json["keyword_query"] as? String, "Ohio State, Michigan")
        XCTAssertEqual(json["server"] as? String, "builtin")
    }

    func testEncodeAddRecordingRulePayloadMultiChannelScope() throws {
        let payload = AddRecordingRulePayload(
            seriesId: "auto",
            channel: "4.1|5.1",
            title: "Local News"
        )
        let json = try encodeToDictionary(payload)
        XCTAssertEqual(json["channel"] as? String, "4.1|5.1")
    }

    func testEncodeAddRecordingRulePayloadRetentionLimit() throws {
        let payload = AddRecordingRulePayload(
            seriesId: "series_1",
            maxEpisodesToKeep: 3
        )
        let json = try encodeToDictionary(payload)
        XCTAssertEqual(json["max_episodes_to_keep"] as? Int, 3)
    }

    func testEncodeAddRecordingRulePayloadServerTarget() throws {
        let payload = AddRecordingRulePayload(
            seriesId: "series_1",
            server: "hdhomerun"
        )
        let json = try encodeToDictionary(payload)
        XCTAssertEqual(json["server"] as? String, "hdhomerun")
    }

    private func encodeToDictionary(_ payload: AddRecordingRulePayload) throws -> [String: Any] {
        let data = try JSONEncoder().encode(payload)
        guard let dict = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            XCTFail("Expected JSON object")
            return [:]
        }
        return dict
    }
}
