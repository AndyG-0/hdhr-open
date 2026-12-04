package org.hdhropen.kit.utilities

import org.hdhropen.kit.models.HDHomeRunRecording
import org.hdhropen.kit.models.HDHomeRunRecordingRule
import org.hdhropen.kit.models.ScheduledAiring

/** Which recording rule a built-in DVR recording or upcoming airing came from. */
object RuleSource {
    /**
     * A short line naming the rule, e.g. "Recorded for Arizona Cardinals".
     * A one-time rule says nothing the title doesn't, so it gets no line.
     */
    fun label(source: String?, title: String?): String? {
        if (source == null || title.isNullOrEmpty()) return null
        return when (source) {
            "sports_team", "sports_top25" -> "Recorded for $title"
            "series" -> "Series rule: $title"
            "keyword" -> "Keyword rule: $title"
            else -> null
        }
    }
}

fun HDHomeRunRecording.ruleLabel(): String? = RuleSource.label(ruleSource, ruleTitle)

fun ScheduledAiring.ruleLabel(): String? = RuleSource.label(ruleSource, ruleTitle)

/** "Game · {team}" for a sports game, otherwise series or single episode. */
fun HDHomeRunRecordingRule.kindLabel(): String = when {
    !sportsTeam.isNullOrEmpty() -> "Game · $sportsTeam"
    isSeriesRule -> "Series Rule"
    else -> "Single Episode"
}
