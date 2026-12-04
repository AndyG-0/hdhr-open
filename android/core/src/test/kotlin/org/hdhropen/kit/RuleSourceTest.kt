package org.hdhropen.kit

import kotlinx.serialization.json.Json
import org.hdhropen.kit.models.HDHomeRunRecording
import org.hdhropen.kit.models.HDHomeRunRecordingRule
import org.hdhropen.kit.models.ScheduledAiring
import org.hdhropen.kit.utilities.RuleSource
import org.hdhropen.kit.utilities.kindLabel
import org.hdhropen.kit.utilities.ruleLabel
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class RuleSourceTest {
    private val json = Json { ignoreUnknownKeys = true }

    @Test
    fun recordingNamesTheTeamItWasRecordedFor() {
        val rec = json.decodeFromString<HDHomeRunRecording>(
            """{"title": "NFL Football", "rule_title": "Arizona Cardinals", "rule_source": "sports_team"}"""
        )
        assertEquals("Recorded for Arizona Cardinals", rec.ruleLabel())
    }

    @Test
    fun seriesAndKeywordRulesAreNamed() {
        assertEquals("Series rule: Jeopardy!", RuleSource.label("series", "Jeopardy!"))
        assertEquals("Keyword rule: barbecue", RuleSource.label("keyword", "barbecue"))
        assertEquals("Recorded for Top 25 · College Football", RuleSource.label("sports_top25", "Top 25 · College Football"))
    }

    @Test
    fun oneTimeAndManualRecordingsSayNothing() {
        assertNull(RuleSource.label("single", "Movie"))
        assertNull(HDHomeRunRecording(title = "T").ruleLabel())
    }

    @Test
    fun upcomingAiringNamesItsTeam() {
        val airing = json.decodeFromString<ScheduledAiring>(
            """{"id": "s1", "title": "NFL Football", "channel_number": "4.1", "start": 0, "status": "scheduled",
               "rule_title": "Arizona Cardinals", "rule_source": "sports_team"}"""
        )
        assertEquals("Recorded for Arizona Cardinals", airing.ruleLabel())
    }

    @Test
    fun gameRuleIsLabelledWithItsTeam() {
        val rule = json.decodeFromString<HDHomeRunRecordingRule>(
            """{"RecordingRuleID": "r1", "SeriesID": "auto", "Title": "Channel 7.1", "DateTimeOnly": 1900000000,
               "DisplayTitle": "Eagles at Cardinals", "SportsGuideState": "waiting_for_guide",
               "SportsTeam": "Arizona Cardinals"}"""
        )
        assertEquals("Eagles at Cardinals", rule.displayTitle)
        assertEquals("waiting_for_guide", rule.sportsGuideState)
        assertEquals("Game · Arizona Cardinals", rule.kindLabel())
        assertEquals("Series Rule", HDHomeRunRecordingRule("r2", "x", "T").kindLabel())
        assertEquals("Single Episode", HDHomeRunRecordingRule("r3", "x", "T", dateTimeOnly = 1.0).kindLabel())
    }
}
