import XCTest
@testable import HDHROpenKit

final class RuleSourceTests: XCTestCase {
    func testRecordingNamesTheTeamItWasRecordedFor() throws {
        let json = #"{"title": "NFL Football", "rule_title": "Arizona Cardinals", "rule_source": "sports_team"}"#
        let rec = try JSONDecoder().decode(HDHomeRunRecording.self, from: Data(json.utf8))
        XCTAssertEqual(rec.ruleLabel, "Recorded for Arizona Cardinals")
    }

    func testSeriesAndKeywordRulesAreNamed() {
        XCTAssertEqual(RuleSource.label(source: "series", title: "Jeopardy!"), "Series rule: Jeopardy!")
        XCTAssertEqual(RuleSource.label(source: "keyword", title: "barbecue"), "Keyword rule: barbecue")
        XCTAssertEqual(
            RuleSource.label(source: "sports_top25", title: "Top 25 · College Football"),
            "Recorded for Top 25 · College Football"
        )
    }

    func testOneTimeAndManualRecordingsSayNothing() {
        XCTAssertNil(RuleSource.label(source: "single", title: "Movie"))
        XCTAssertNil(HDHomeRunRecording(title: "T").ruleLabel)
    }

    func testUpcomingAiringNamesItsTeam() throws {
        let json = #"""
        {"id": "s1", "title": "NFL Football", "channel_number": "4.1", "start": 0, "status": "scheduled",
         "rule_title": "Arizona Cardinals", "rule_source": "sports_team"}
        """#
        let airing = try JSONDecoder().decode(ScheduledAiring.self, from: Data(json.utf8))
        XCTAssertEqual(airing.ruleLabel, "Recorded for Arizona Cardinals")
    }

    func testGameRuleIsLabelledWithItsTeam() throws {
        let json = #"""
        {"RecordingRuleID": "r1", "SeriesID": "auto", "Title": "Channel 7.1", "DateTimeOnly": 1900000000,
         "DisplayTitle": "Eagles at Cardinals", "SportsGuideState": "waiting_for_guide", "SportsTeam": "Arizona Cardinals"}
        """#
        let rule = try JSONDecoder().decode(HDHomeRunRecordingRule.self, from: Data(json.utf8))
        XCTAssertEqual(rule.displayTitle, "Eagles at Cardinals")
        XCTAssertEqual(rule.sportsGuideState, "waiting_for_guide")
        XCTAssertEqual(rule.kindLabel, "Game · Arizona Cardinals")
        XCTAssertEqual(HDHomeRunRecordingRule(recordingRuleId: "r2", seriesId: "x", title: "T").kindLabel, "Series Rule")
        XCTAssertEqual(
            HDHomeRunRecordingRule(recordingRuleId: "r3", seriesId: "x", title: "T", dateTimeOnly: 1).kindLabel,
            "Single Episode"
        )
    }
}
